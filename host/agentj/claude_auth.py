"""Shared desktop auth is independent from service auth; never copy shell secrets."""
import contextlib
import json
import os
import re
import threading
from pathlib import Path

from . import harness, service


API_SETTINGS_SOURCES = ("user settings.json", "project settings.json", "project settings.local.json")


def api_settings(environ, cwd=None):
    """Return only fixed API-setting names from readable native JSON settings."""
    from .keys_found import Unsafe, read_file
    from .service_runtime import CLAUDE_API_NAMES

    home = Path(environ.get("HOME") or Path.home())
    config = Path(environ.get("CLAUDE_CONFIG_DIR") or home / ".claude")
    paths = [config / "settings.json"]
    if cwd:
        paths.extend(Path(cwd) / ".claude" / name for name in ("settings.json", "settings.local.json"))
    found = {}
    for source, path in zip(API_SETTINGS_SOURCES, paths):
        try:
            settings = json.loads(read_file(str(path)))
        except (Unsafe, OSError, ValueError, RecursionError):
            continue
        if not isinstance(settings, dict):
            continue
        env = settings.get("env")
        names = [k for k in CLAUDE_API_NAMES if isinstance(env, dict) and isinstance(env.get(k), str) and env[k].strip()]
        if isinstance(settings.get("apiKeyHelper"), str) and settings["apiKeyHelper"].strip():
            names.append("apiKeyHelper")
        if names:
            found[source] = names
    return found


SUBSCRIPTION = "claude-subscription"


def select_subscription(root):
    from .state import _write_private
    _write_private(Path(root) / SUBSCRIPTION, b"1\n")


# State folder -> the login's auth-rescue record (or None): a subscription login succeeded and its marker (or that record)
# is not on disk yet. auth-rescue.json carries DUE_KEY for the same thing across a restart.
DUE = {}
DUE_KEY = "subscription_due"
_AT = {}                    # state folder -> (what was due, when the active account had last been switched then)
_SETTLE = threading.Lock()


def _still_due(root):
    """The caller holds _SETTLE. What `agentj account` in another process has made void by a switch is dropped here."""
    root = Path(root)                    # as State.root, the key everywhere
    if root not in DUE:
        return False
    from . import accounts

    now, (what, at) = accounts.load(root)["harness"]["claude"].get("switched"), _AT.get(root, (_AT, None))
    if what is DUE[root] and at != now:
        DUE.pop(root)
        return False
    _AT[root] = DUE[root], now
    return True


def due(root):
    """A subscription login without a new token has just succeeded."""
    root = Path(root)
    with _SETTLE:
        if not _still_due(root):
            _AT.pop(root, None)
            DUE[root] = None
            _still_due(root)


def switched(st, change):
    """Another account is the active one now, and its switch has kept the subscription choice: what the login before it still
    had to write is void. change(meta) sets the new account's record in the same step."""
    from . import auth_rescue

    with _SETTLE:
        DUE.pop(st.root, None)
        meta = auth_rescue.read_meta(st)
        meta.pop(DUE_KEY, None)
        change(meta)
        auth_rescue.write_meta(st, meta)


def settle_subscription(st):
    """Write the marker of a login that already succeeded. None: nothing was due; True: written now; False: still due.
    A failure is not the login's: the choice holds in memory meanwhile and the next call tries again."""
    from . import auth_rescue

    with _SETTLE:
        meta = auth_rescue.read_meta(st)
        if not _still_due(st.root) and not meta.get(DUE_KEY):
            return None
        if st.root not in DUE:
            _AT.pop(st.root, None)
            DUE[st.root] = None
            _still_due(st.root)
        record = DUE[st.root]
        lost = record is not None and meta.get("claude") != record
        try:
            if not (st.root / SUBSCRIPTION).is_file():
                select_subscription(st.root)
        except OSError:
            if lost or not meta.get(DUE_KEY):
                with contextlib.suppress(OSError):
                    auth_rescue.write_meta(st, {**meta, **({"claude": record} if lost else {}), DUE_KEY: True})
            return False
        if lost or meta.pop(DUE_KEY, None):
            meta.pop(DUE_KEY, None)
            try:
                auth_rescue.write_meta(st, {**meta, **({"claude": record} if lost else {})})
            except OSError:
                return False
        DUE.pop(st.root)
        return True


def subscription_selected(root=None):
    from . import accounts, auth_rescue
    from .state import State

    try:
        root = Path(root) if root is not None else None
    except TypeError:
        return False
    st = State(root)
    if (st.root / SUBSCRIPTION).is_file() or st.root in DUE or auth_rescue.read_meta(st).get(DUE_KEY):
        return True
    account = accounts.load(st.root)["harness"]["claude"]
    if "subscription" in account:
        return account["subscription"]
    if account["active"] and account.get("switched"):
        return True
    meta = auth_rescue.read_meta(st).get("claude")
    return isinstance(meta, dict) and meta.get("route") == "setup_token"


def subscription_environment(env, root=None):
    # The billing choice applies to the child, regardless of how the service inherited the API credentials.
    return service.claude_subscription_environment(env) if subscription_selected(root) else dict(env)


def conflict_sources(root, *, login=False, managed_launchd=None):
    """Return fixed source labels and supported credential names for subscription switching."""
    from . import auth_rescue
    from .state import State

    sources = {}
    external = auth_rescue.external_auth_sources()
    process = service.claude_external_environment(os.environ)
    external["process"] = process
    if service.platform() == "macos":
        if managed_launchd is None:
            managed_launchd = service.managed_launchd_claude()
        # A launchd EnvironmentVariables value overrides the manager's environment for this job.
        # Keep manager-defined names as a separate manual source even when the values match.
        external["launchd environment"] = service.launchd_manager_claude()
        if managed_launchd and service.launchd_claude_service_process():
            for name, value in managed_launchd.items():
                if process.get(name) == value:
                    process.pop(name, None)
        if not managed_launchd:
            names = service.launchd_api_names(service.plist_path(service.name()))
            if names:
                sources["launchd plist"] = names
    for source, env in external.items():
        names = [name for name in auth_rescue.OUTRANK if env.get(name)]
        if login and source != "process" and env.get(service.TOKEN_ENV):
            names.append(service.TOKEN_ENV)
        if names:
            sources[source] = names
    cfg = State(Path(root)).agent_config() or {}
    cwd = cfg.get("dir") if cfg.get("kind") == "claude" else None
    sources.update(api_settings(os.environ, cwd))
    return sources


def describe_sources(sources):
    return [f'{source} ({", ".join(names)})' for source, names in sources.items()]


def managed_api_names():
    from .auth_rescue import service_env_path
    from .service_runtime import CLAUDE_API_NAMES
    path = os.environ.get("AGENTJ_SERVICE_ENV_FILE") or service_env_path()
    loaded = service.loaded_claude_api_names()
    return [name for name in CLAUDE_API_NAMES if name in loaded or (path and service.env_file_has(path, name))]


def available(*, running=False, svc=None):
    import os
    env = dict(os.environ)
    if not running:
        for key in service.CLAUDE_AUTH_ENV:
            env.pop(key, None)  # invoking terminal is not the background service
        svc = service.status() if svc is None else svc
        if svc.get("installed"):
            env.update(service.claude_env(service.env_file(svc.get("name") or service.name())))
    return harness.claude_login(env)[0] in ("ok", "env")


def require_transition(st, old, candidate, *, running=False):
    from . import preferences
    cfg = st.config().get("agent") or {} if st.exists() else {}
    if cfg.get("kind") != "claude":
        return
    if preferences.get(candidate, "agent.session_mode") != "independent":
        return
    if preferences.get(old, "agent.session_mode") == "independent":
        return
    try:
        ready = available(running=running)
    except (OSError, service.ServiceError):
        ready = False
    if not ready:
        raise preferences.ConfigError("agent.session_mode", service.token_hint(service.name()))


def login_failure(text):
    return isinstance(text, str) and bool(re.search(r"not logged in|please run /login|authentication required", text, re.I))


def failure_notice(lang="zh"):
    if lang == "en":
        return ("Claude is not logged in for the Agent J host's service. On your paired phone: Settings → Emergency repair → AI login rescue "
                "signs it in again. For command-line troubleshooting, open Web Terminal on your phone and run `claude` and /login "
                "(Keychain on macOS), or `claude setup-token` and write the token to the private service env file "
                "(chmod 600), then `agentj service restart`. Never paste the token into chat.")
    return ("Agent J 主机上的服务没有 Claude 登录。先在手机 设置 → 紧急修复 → AI 登录救援 可以直接重新登录。需要命令排障时，用手机的网页终端："
            "在终端运行 `claude` 并 /login 一次（macOS 存进钥匙串），"
            "或 `claude setup-token` 后自己写入服务专用 env 文件（chmod 600），再运行 `agentj service restart`。"
            "不要把 token 发到聊天里。")


_SWITCH_PATTERNS = (
    ("native_cli_unsupported", r"(?:unknown|unrecognized) (?:option|argument|flag)[^\n]{0,80}--"),
    ("quota_exhausted", r"weekly limit|5-hour limit|insufficient[ _-]quota|quota (?:exceeded|exhausted)|"
                        r"credit balance is too low|out of credits|hit your limit|limit will reset|payment required|"
                        r"(?:http|api error:)\s*402\b"),
    ("rate_limited", r"rate[ _-]limit|too many requests|(?:http|api error:)\s*429\b"),
    ("region", r"country, region, or territory not supported|unsupported (?:country|region)|region (?:is )?not supported"),
    ("network", r"unable to connect|connection (?:error|refused|reset|timed out)|econnreset|econnrefused|eai_again|"
                r"enotfound|etimedout|certificate (?:error|verify|has expired)|self.signed certificate|"
                r"proxy authentication required|http\s*407\b"),
    ("plan", r"subscription (?:does not|doesn't|is required)|requires (?:an? )?(?:active )?subscription|"
             r"only available with [^\n]{0,100}subscription|disabled claude subscription access"),
    ("model_missing", r"model (?:not found|does not exist|is not available|is not supported)|invalid model|"
                      r"unknown model|unsupported model|error with the selected model|not_found_error[^\n]*\bmodel\b"),
    ("not_logged_in", r"not logged in|please run /login|authentication required|"
                      r"(?:oauth|refresh) token.{0,20}(?:expired|revoked|invalid)|"
                      r"login (?:has )?expired|(?:sign in|log in) again"),
    ("auth", r"authentication_error|invalid (?:x-)?api[ -]key|invalid bearer token"),
    ("access", r"permission_error|access denied|403\s+forbidden"),
)
SWITCH_FAILURES = frozenset(code for code, _ in _SWITCH_PATTERNS)


def switch_failure(text):
    from . import auth_rescue

    text = auth_rescue.plain(text).lower()
    if auth_rescue.USAGE_LIMIT_RE.search(text):
        return "quota_exhausted"
    return next((code for code, pattern in _SWITCH_PATTERNS if re.search(pattern, text)), None)


def result_failure(event):
    """Select only known error fields from a failed Claude print/stream envelope."""
    if not isinstance(event, dict) or not (event.get("is_error") or event.get("error")
                                           or event.get("subtype") not in ("success", None)):
        return ""
    values = [event.get("result")]
    errors = event.get("errors")
    if isinstance(errors, list):
        values.extend(errors[:16])
    error = event.get("error")
    values.append(error)
    if isinstance(error, dict):
        values.extend(error.get(k) for k in ("type", "message", "code"))
    return "\n".join(v[:8192] for v in values if isinstance(v, str))


def probe_failure(stdout, stderr):
    try:
        event = json.loads(stdout)
    except ValueError:
        return switch_failure(stdout) or switch_failure(stderr)
    return switch_failure(result_failure(event)) or switch_failure(stderr)
