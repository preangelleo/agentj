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


ROUTES = {"claude": ("setup_token", "paste", "login"), "codex": ("device",),
          "opencode": ("provider_key",), "kimi": ("device",)}
KINDS = tuple(ROUTES)
META = "auth-rescue.json"           # state dir, 0600: dates and outcomes only — never a code or token
TOKEN_DAYS = 365                     # `claude setup-token`: "long-lived (1-year) auth token" (2.1.296 banner, official docs)
WARN_DAYS = 7                        # P288: the phone shows 「还有 N 天」 + 现在续期 from this many days before the expiry
MARKS = (7, 3, 1)                    # P288: one reminder per expiry on each of these days left (smallest crossed mark only)
RENEW_ROUNDS = 3                     # P288: an authorize link that expired / a refused code opens a new round, this many in all
FOREGROUND_TIMEOUT = 65.0             # whole foreground flight, including discovery
HEALTH_TIMEOUT = 60.0                # P288: one daily tool-free call per harness, bounded
HEALTH_DELAY = float(os.environ.get("AGENTJ_TEST_AUTH_HEALTH_DELAY") or 600)   # s after serve start before the first one
ALERT_GAP = 600                      # one phone alert per harness per 10 minutes
CODE_WAIT = 600                      # the Claude flow keeps its PTY (and PKCE verifier) for 10 minutes
URL_WAIT = 45
SCREEN_SECS = 25.0
TOKEN_RE = re.compile(r"sk-ant-oat0[12]-[A-Za-z0-9_\-]{40,}")
CLAUDE_URL_RE = re.compile(r"https://(?:claude\.(?:com|ai)|console\.anthropic\.com|platform\.claude\.com)/\S*oauth/authorize\?\S+")
CODEX_URL_RE = re.compile(r"https://auth\.openai\.com/\S+")
CODEX_CODE_RE = re.compile(r"\b[A-Z0-9]{4}-[A-Z0-9]{4,6}\b")
# P305: `kimi login` (2.2.0, apps/kimi-code/src/cli/sub/login-flow.ts) prints on stderr "Opening browser for Kimi device login:
# <url>" / "… enter code: <code>" / "Code expires in <n>s."; the URL is on the region's auth host (auth.kimi.com · auth.kimi.ai)
KIMI_URL_RE = re.compile(r"https://(?:[a-z0-9-]+\.)*kimi\.(?:com|ai)/\S+")
KIMI_CODE_RE = re.compile(r"enter code:\s*([A-Za-z0-9-]{4,16})")
ANSI_RE = re.compile(r"\x1b\[[0-9;?<>=]*[a-zA-Z~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][A-Z0-9]|\x1b[=>78]")
CLAUDE_STRIP = ("CLAUDECODE", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_AGENT_SDK_SESSION_ID",
                "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_PID",
                "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_EFFORT", "CLAUDE_CODE_EXECPATH")
OUTRANK = ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY")   # official precedence: both win over CLAUDE_CODE_OAUTH_TOKEN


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
_BALANCE = ("creditbalanceistoolow", "insufficient_quota", "insufficientquota", "insufficientbalance", "outofcredits",
            "credits_depleted", "quotaexceeded", "paymentrequired", "checkyourplanandbilling", "balanceistoolow",
            "余额不足", "额度用完", "充值")
_RATE = ("ratelimit", "rate_limit", "toomanyrequests", "usagelimit", "usage_limit", "limitreached", "限流",
         "weeklylimit", "5-hourlimit")
_LOGIN = ("notloggedin", "pleaserun/login", "loginexpired", "authenticationrequired", "oauthtokenhasexpired",
          "tokenhasexpired", "tokenexpired", "invalidapikey", "invalidbearertoken", "authentication_error",
          "unauthorized", "unauthorised", "refreshtoken", "signinagain", "loginagain", "pleaselogin", "loggedout",
          "revoked", "登录已失效", "还没登录", "没有claude登录", "未登录",
          "hasdisabledclaudesubscriptionaccess")   # 0269 #462: the account's org turned subscriptions off → sign in with another


# P423 #138: a plan's usage / quota used up is never a login, whatever status it comes with (Kimi Code 2.2.0 over ACP sends
# auth_required "[provider.auth_error] 403 You've reached your monthly usage limit for this billing cycle"). One test for every
# harness's probe and runtime; OpenCode's provider_error_reason reads USAGE_LIMIT_RE too.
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
    if quota_used(text):                 # P423 #138: any other used-up quota wording, before the login words
        return "balance"
    if any(w in s for w in _LOGIN) or re.search(r"\b401\b", text):
        return "login"
    return None


# ------------------------------------------------------------------ the interactive screens a restart can stop at
# action: auto = fixed keys, always safe (or the same decision harness_setup already pre-answers) · confirm = the phone may
# press these fixed keys (「代按确认」) · fail = cannot be answered by keys (the login is not effective) · info = never blocks.
# Keys were measured on Claude Code 2.1.296 / Codex 0.162.1 (the trust screen's default is 「No, exit」: Enter alone exits).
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
    # #461 (0.162.1): Esc = skip, nothing trusted; Down+Enter would be 「Trust all and continue」 (blanket, never).
    # Ahead of trust (round 3): when both texts are in the accumulated view, Enter never lands on the hooks screen.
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


def effective_auth_env(process: bool = True, service: bool = True) -> dict:
    """Read only exact Claude auth names. Loaded environment.d and set-environment are reflected by the user manager;
    the service EnvironmentFile overrides manager values. Values stay in memory, never in views/logs or metadata.
    #427: process=False / service=False = only the sources Agent J does not write (a token there outlives a switch)."""
    use_service = service
    from . import service
    keys = (*OUTRANK, "CLAUDE_CODE_OAUTH_TOKEN")
    result = {k: os.environ[k] for k in keys if k in os.environ} if process else {}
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
                result.update({k: values[k] for k in keys if k in values})
            except (keys_found.Unsafe, OSError):
                pass
    except (keys_found.Unsafe, OSError):
        pass
    manager = keys_found.manager_env()
    result.update({k: manager[k] for k in keys if k in manager})
    path = service_env_path() if use_service else None
    if path:
        result.update(service.private_env(path, keys, "bad_claude_env"))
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
class Pty:
    """One child in a private PTY. Output is kept only in memory (bounded) for pattern scans."""

    def __init__(self, argv, cwd, env, cols=1000, rows=50):
        import pty, fcntl, termios, struct
        self.master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        try:
            self.proc = subprocess.Popen(fence.unfenced(argv, cwd), cwd=cwd, env=env, stdin=slave, stdout=slave, stderr=slave,
                                         start_new_session=True, close_fds=True)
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
        self.cwd = cwd or tempfile.gettempdir()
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
        _consume_login_start()
        self.pty = Pty(argv, self.cwd, env)
        m = self.pty.wait_for(CLAUDE_URL_RE, URL_WAIT)
        if not m:
            self.close()
            raise RescueError("no_url")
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
        self.proc = subprocess.Popen(fence.unfenced([exe, "login", "--device-auth"], slot=self.slot), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, env=env, start_new_session=True, cwd=tempfile.gettempdir())
        os.set_blocking(self.proc.stdout.fileno(), False)
        end = time.monotonic() + URL_WAIT
        while time.monotonic() < end:
            if self.bound_live is not None and not self.bound_live():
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
                    self.close(restore=False, keep=True)     # P288: the backup stays until the live check passed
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


# ------------------------------------------------------------------ Kimi Code: device code (P305)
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
        self.proc = subprocess.Popen(fence.unfenced([exe, "login", "--region", self.region]), stdin=subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, start_new_session=True,
                                     cwd=tempfile.gettempdir())
        os.set_blocking(self.proc.stdout.fileno(), False)
        end = time.monotonic() + URL_WAIT
        while time.monotonic() < end:
            self._read(.3)
            txt = plain(self.out)
            url, code = kimi_authorization(txt)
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
    if kind == "kimi":                    # P305: no one-shot print mode — one ACP session in plan mode (agent_kimi.probe)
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
        "confirm_title": "AI 登录救援：重新登录 {h}",
        "account_added": "已登记 {h} 账号「{n}」：正在用的账号没变。要换过去：设置 → AI 里点它，或说「换 {h} {n}」。",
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
        "confirm_title": "AI login rescue: sign in to {h} again",
        "account_added": "Added the {h} account 「{n}」; the account in use did not change. To switch: tap it in Settings → AI, or say "
                         "\"switch {h} to {n}\".",
    },
}
LABEL = {"claude": "Claude Code", "codex": "Codex", "opencode": "OpenCode", "kimi": "Kimi Code"}
WHY = {
    "zh": {"no_binary": "这台Agent J 主机上找不到这个程序", "no_url": "官方登录命令没有给出授权链接", "no_code": "Codex 没有给出设备码",
           "device_disabled": "Codex 设备码登录未开启：先在 ChatGPT 设置 → 安全 里打开「设备码登录」（官方要求），再点一次",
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
           'execution_error':'处理确认请求时出错，请重试', 'approval_unavailable':'确认暂不可用，请重试', 'questioned':'主人对此有疑问，尚未执行'},
    'en': {'denied':'the owner denied this operation', 'no_device':'no paired remote can approve',
           'session_changed':'the settings request changed; start again', 'estop':'Stop everything is on; nothing ran',
           'serve_stop':'the host service stopped', 'source_unavailable':'the request source could not be verified',
           'execution_error':'the confirmation request failed; retry', 'approval_unavailable':'confirmation unavailable; retry', 'questioned':'the owner has a question; nothing ran'},
}.items():
    WHY[_language].update(_messages)


class Rescue:
    """serve's one instance: status for the phone, alerts, the flows, recovery and self-check."""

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
        self.pending_login = None              # 0269-login: (hit, monotonic) → the next notice page gets 「重新登录」
        from .login_flow import Login
        self.login = Login(self)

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
            running = f and f.get("kind") == k and not f.get("account") and f.get("stage") not in ("done", "failed")
            r = {"kind": k, "label": LABEL[k], "installed": bool(exe), "current": self.current() == k,
                 "state": "checking" if checking else "unknown" if invalid else st.get("cls") or "ok", "routes": list(ROUTES[k])}
            r["expiry"] = expiry_kind(k, meta)                   # P288: known / unknown / auto / none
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
                r["conflicts"] = conflicts()
            if k in self.last and not (checking or invalid):
                r["last"] = self.last[k]
            rows.append(r)
        flow = None
        if f:
            flow = {k: f[k] for k in ("kind", "route", "stage", "url", "code", "expires_at", "why", "round", "rounds",
                                                 "reopened", "region", "saved", "account")
                    if f.get(k) is not None}
        dot = any(r["state"] == "login" or r.get("warn") for r in rows)
        out = {"harnesses": rows, "flow": flow, "dot": dot}
        due = rows[0].get("token")
        if due and 0 <= due["days_left"] <= WARN_DAYS and rows[0]["installed"]:
            rem = meta["claude"].get("reminded") if isinstance(meta["claude"].get("reminded"), dict) else {}
            marks = rem.get("marks") if rem.get("expires") == due["expires"] and isinstance(rem.get("marks"), list) else []
            out["renew"] = {"kind": "claude", "days_left": max(due["days_left"], 0), "expires": due["expires"],
                            "mark": min(marks) if marks else None}   # P288: the phone's 「现在续期」 card (dismissed per mark)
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

        async def go():
            v = await asyncio.to_thread(self.view)
            post(send, lambda s, v=v: {"t": "auth_rescue", "view": v})
        bg = getattr(self.host, "_bg", None)
        (bg(go(), "auth_view") if bg else asyncio.ensure_future(go()))

    # ---- start (passkey) and the flows
    def _busy(self):
        return self.login.active or (self.flow and self.flow.get("stage") not in ("done", "failed"))

    async def start(self, kind: str, route: str, *, remote=None, account=None, notice=False) -> dict:
        """account: #427 {"name"} = sign a NEW account in (its own slot); the login in use is never overwritten."""
        if route not in ROUTES.get(kind, ()):
            return {"ok": False, "why": "unsupported"}
        if self._busy():
            return {"ok": False, "why": "busy"}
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
        failure = {}
        ok = await self._confirm(kind, name, remote=remote, failure=failure)
        if not ok:
            return {"ok": False, "why": failure.get('why', 'approval_unavailable')}
        context = failure.get('_context')
        stale = notice and not await asyncio.to_thread(self.notice_route, kind)
        if stale or self._busy():
            if context is not None:
                context.discard()
            return {"ok": False, "why": "unsupported" if stale else "busy"}
        bg = getattr(self.host, "_bg", None)
        if kind == "opencode":
            work = self._confirmed_start(provider_runtime.request_key(self.host, provider, session=remote), context, kind)
            (bg(work, "auth_rescue") if bg else asyncio.ensure_future(work))
            return {"ok": True, "provider": provider}
        self.cancel.clear()
        self.flow = {"kind": kind, "route": route, "stage": "starting", "_remote": remote, **({"account": name} if name else {})}
        self.broadcast()
        try:
            self.host.st.log("auth_rescue_start", agent=kind, status=route)
        except Exception:  # noqa: BLE001
            pass
        coro = {"device": self._kimi if kind == "kimi" else self._codex, "setup_token": self._claude_pty,
                "login": self._claude_pty, "paste": self._claude_paste}[route]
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
            return await work
        finally:
            if context is not None:
                context.discard()
            _LOGIN_START.reset(token)

    async def _start_command(self, start):
        scope = _LOGIN_START.get()
        def checked():
            if scope is not None:
                if scope.owner is not self:
                    raise RescueError('session_changed')
                scope.check()
            return start()
        return await asyncio.to_thread(checked)

    async def _confirm(self, kind: str, account: str | None = None, *, remote=None, failure=None, screen=None, request_id=None) -> bool:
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
            summary = self._summary(kind, account)
            inp = {"summary": summary}
            if screen is not None:
                label = self.last["claude"]["screen"]["label"]
                inp = {"summary": label, "operation": "press_screen", "harness": kind,
                       "screen_id": screen.wire_id, "action": screen.action, "request_id": request_id}
            context = SettingsContext.capture(self.host, self, remote, inp) if scoped else None
            res = await ask("AuthRescue", inp, batch=False, always_ask=True, _host_card=True,
                            **({'_settings_context': context} if context else {}),
                            **({"_settings_session": remote, "only": remote.device, "require_passkey": True} if scoped else {}))   # P573: one button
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
            'group_source':'source_unavailable', 'unverified_trigger':'source_unavailable',
            'authority_changed':'session_changed', 'native_context_changed':'session_changed',
            'session_changed':'session_changed', 'passkey_required':'passkey', 'question':'questioned'}.get(reason, 'approval_unavailable')
        if context:
            context.discard()
        return False

    def _summary(self, kind: str, account: str | None = None) -> str:
        if account:      # 0.26.9 #452: one plain sentence — a NEW account, the one in use is not touched
            if self.lang() == "en":
                return f"Add another {LABEL[kind]} account “{account}”: sign in with a different account; the one in use is not affected."
            return f"添加另一个 {LABEL[kind]} 账号「{account}」：请用另一个账号登录，现在这个不受影响。"
        if self.lang() == "en":
            return (self.t("confirm_title", h=LABEL[kind]) + ".\nAgent J runs the official login command on the Agent J host "
                    "and shows you its link / code. The new credential is stored only on the Agent J host (0600). The owner confirms on a paired remote.")
        return (self.t("confirm_title", h=LABEL[kind]) + "。\nAgent J 会在这台Agent J 主机上运行官方登录命令，把授权链接 / 设备码给你；"
                "新凭据只存在这台Agent J 主机上（0600）。需主人在已配对的遥控器上确认。")

    def _end(self, kind, result, why=None, **extra):
        self.credential_stamp = None  # recheck after any active flow that a foreground poll had to skip
        acct = (self.flow or {}).get("account")
        self.flow = {"kind": kind, "route": (self.flow or {}).get("route"),
                     "stage": "done" if result in ("recovered", "added") else "failed",
                     **({"account": acct} if acct else {}), **({"why": self.why(why, **extra.pop("fmt", {}))} if why else {})}
        if not acct:  # #568: adding an account owns flow.account, never the login-rescue history
            self.last[kind] = {"result": result, "at": int(time.time()), **({"why": why} if why else {}), **extra}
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
        flow = CodexFlow()
        try:
            url, code, ttl = await self._start_command(flow.start)
        except RescueError as e:
            return self._end("codex", "failed", e.args[0])
        self.flow.update(stage="device", url=url, code=code, expires_at=int(time.time()) + ttl, round=1, rounds=1)
        self.broadcast()
        res = await asyncio.to_thread(flow.wait, self.cancel)
        if res != "ok":
            return self._end("codex", "failed", res)
        # P288: the CLI already wrote the new auth.json; a few-second live call decides. Failure → the previous bytes back.
        self.flow.update(stage="verifying", saved=True)
        self.broadcast()
        hc = await asyncio.to_thread(health_check, "codex")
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
        try:
            url, code, ttl = await self._start_command(flow.start)
        except (RescueError, OSError, asyncio.CancelledError) as e:
            await asyncio.to_thread(accounts.discard_slot, root, "codex", iid)
            if isinstance(e, asyncio.CancelledError):
                raise
            return self._end("codex", "failed", e.args[0] if isinstance(e, RescueError) else 'io')
        self.flow.update(stage="device", url=url, code=code, expires_at=int(time.time()) + ttl, round=1, rounds=1)
        self.broadcast()
        res = await asyncio.to_thread(flow.wait, self.cancel)
        if res != "ok":
            await asyncio.to_thread(accounts.discard_slot, root, "codex", iid)
            return self._end("codex", "failed", res)
        self.flow.update(stage="verifying")
        self.broadcast()
        hc = await asyncio.to_thread(health_check, "codex", HEALTH_TIMEOUT, {"CODEX_HOME": str(slot)})
        if not hc["ok"]:
            await asyncio.to_thread(accounts.discard_slot, root, "codex", iid)
            return self._end("codex", "failed", "quota" if hc.get("cls") in ("balance", "rate_limit") else "verify_codex")
        try:
            item = await asyncio.to_thread(accounts.commit_codex, root, iid, name, self.lang())
        except accounts.AccountError as e:
            return self._end("codex", "failed", e.args[0])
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
        try:
            url, code, ttl = await self._start_command(flow.start)
        except RescueError as e:
            return self._end("kimi", "failed", e.args[0])
        self.flow.update(stage="device", url=url, code=code, expires_at=int(time.time()) + ttl, region=flow.region)
        self.broadcast()
        res = await asyncio.to_thread(flow.wait, self.cancel)
        if res != "ok":
            return self._end("kimi", "failed", res if res != "device_disabled" else "failed")
        self.flow.update(stage="verifying", saved=True)
        self.broadcast()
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
            if self.cancel.is_set():
                await asyncio.to_thread(flow.close)
                return None
            self.flow.update(stage="url", url=url, expires_at=int(time.time()) + CODE_WAIT, round=rnd,
                             rounds=RENEW_ROUNDS)
            self.broadcast()
            outcome: dict = {}
            res = await self._claude_round(flow, route, outcome)
            if res.get("result") == "saved":
                self.flow["saved"] = True
                if outcome.get("item"):
                    return self._account_added("claude", outcome["item"])
                return await self.recover("claude", route=route)
            if self.cancel.is_set():
                return None                       # cancel_flow already ended it
            why = outcome.get("why") or ("expired" if res.get("result") in ("expired", "gone") else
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
            # r1 B-2: the token route checks then writes through _store_token (gated). The /login route validates and
            # writes inside Claude's own process in one step (B-3 accepted residual, n5a-design.md): not marked.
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

    async def _request_secret(self, card):
        # A confirmed settings flow is still tied to the live remote that started it.
        remote = (self.flow or {}).get('_remote')
        if remote is None:
            return await self.host.elevate.request(card)
        from . import provenance
        card['only'] = remote.device
        with provenance.paired_request(lambda: self.host._paired_live(remote)):
            return await self.host.elevate.request(card)

    async def _claude_paste(self):
        self.flow.update(stage="paste")
        self.broadcast()
        outcome: dict = {}

        def sink(value: bytearray) -> dict:
            tok = bytearray(bytes(value).strip())
            return self._store_token(tok, outcome)

        from . import elevate
        elevate.validating_sink(sink)             # r1 B-2: live check → gate → write (_store_token)
        card = self._card("CLAUDE_CODE_OAUTH_TOKEN",
                          "在任何一台装了 Claude Code 的Agent J 主机运行 `claude setup-token` 得到的长期 token（以 sk-ant-oat 开头）；先实测再存进本机服务 env 文件（0600）"
                          if self.lang() == "zh" else
                          "The long-lived token from `claude setup-token` on any computer with Claude Code (starts with sk-ant-oat); "
                          "live-checked, then stored in the Agent J host's service env file (0600)", sink)
        res = await self._request_secret(card)
        if res.get("result") != "saved":
            return self._end("claude", "failed", outcome.get("why") or "cancelled")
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
            # 0.30.7 N5a: after the live check, before any write — the authority / live task pinned at the answer must
            # still hold (elevate.sink_write_gate raises inside the card's save; no-op outside it).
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
            # P288: replaced at once, the expiry recounted from today; the reminder marks start over for the new expiry
            meta["claude"] = {"minted": date.today().isoformat(), "route": "setup_token",
                              **({"replaced": old["expires"]} if old else {})}
            h = meta.get("health") if isinstance(meta.get("health"), dict) else {}
            h["claude"] = {"at": int(time.time()), "ok": True}
            meta["health"] = h
            write_meta(self.host.st, meta)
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
        self.cancel.set()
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
        self.flow = verification = {**(self.flow or {}), "kind": kind, "stage": "verifying"}

        if retry:
            record.verification = verification

        task = asyncio.current_task()

        def replaced():
            if kind == "claude" and self.flow is not verification:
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
        if kind == "claude" and route != "login":
            bad = conflicts()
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
        self.host.agent_notice(msg)
        return {"ok": True}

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
        bg = getattr(self.host, "_bg", None)
        coro = self.recover(kind, press=(bid,))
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

    # ---- daily (P288: 7 / 3 / 1 reminders + the health check)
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

    async def loop(self, every: float = 3600):
        """Hourly. Reminders and the health check wait for daytime (browser_login's quiet hours): a push at 00:05 helps no
        one, and a day's mark / check is still sent the same day once the morning comes."""
        from .browser_login import quiet
        started = time.monotonic()
        while True:
            wait = every
            if quiet():
                await asyncio.sleep(every)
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
                wait = min(every, left + 1)
            await asyncio.sleep(wait)
