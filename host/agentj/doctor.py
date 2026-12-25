"""`agentj doctor [--json]` (L3-min): one line per check — ✓ ok · ! warn · ✗ fail — with a fix hint; exit 0 unless a ✗.

Never prints a secret: credential files are only tested for existence, environment variables only by NAME, paths under
the home directory are shown with `~`. Network checks are short (≤ 6 s each) and side-effect free: the relay probe opens a
device socket on a random, unused channel (no host, no pairing, no state) and expects the relay's `{"t":"host"}` greeting;
the API probe posts an empty body and expects `400 bad_request` (no ledger is written for a malformed envelope).
"""
from __future__ import annotations

import asyncio
import contextlib
import errno
import json
import os
import re
import pathlib
import platform as _pf
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

from . import DIST, __version__, cloud, fence, gate, harness, names, service, update, wire
from .state import DEFAULT_RELAY, State
from . import proxy

OK, WARN, FAIL = "ok", "warn", "fail"
MARK = {OK: "✓", WARN: "!", FAIL: "✗"}
NET_TIMEOUT = 6
DOCTOR_RELAY_WAIT = 20


def _c(cid: str, status: str, summary: str, hint: str = "") -> dict:
    return {"id": cid, "status": status, "summary": summary, "hint": hint}


tilde = service.tilde


def _why(e: BaseException) -> str:
    """P192 (B18): a failed check keeps its exception message, not only the class — redacted first (keys, high-entropy
    strings, e-mail, home paths, private IPs via privacy.redact; every URL cut to scheme + host, since a path or query
    can carry a token) and cut to 160 characters. Falls back to the class name alone."""
    msg = " ".join(str(e).split())
    if msg:
        msg = re.sub(r"(\b[a-z][a-z0-9+.-]*://[^\s/?#]+)\S*", r"\1/…", msg, flags=re.I)
        try:
            from . import privacy
            msg = privacy.redact(msg, paths=True)
        except Exception:  # noqa: BLE001 — no message rather than an unredacted one
            msg = ""
    return f"{type(e).__name__}: {_short(msg, 160)}" if msg else type(e).__name__


def _short(s: str, n: int = 60) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _distro() -> str:
    try:
        with open("/etc/os-release") as f:
            kv = dict(line.rstrip("\n").split("=", 1) for line in f if "=" in line)
    except OSError:
        return ""
    return (kv.get("ID", "") + " " + kv.get("ID_LIKE", "")).replace('"', "").lower()


def _bwrap_hint() -> str:
    d = _distro()
    if any(x in d for x in ("debian", "ubuntu")):
        return "sudo apt-get install -y bubblewrap socat"
    if any(x in d for x in ("fedora", "rhel", "centos")):
        return "sudo dnf install bubblewrap"
    if "arch" in d:
        return "sudo pacman -S bubblewrap"
    if "suse" in d:
        return "sudo zypper install bubblewrap"
    return "install bubblewrap: apt / dnf / pacman install bubblewrap"


def _is_wsl() -> bool:
    try:
        with open("/proc/version") as f:
            return "microsoft" in f.read().lower()
    except OSError:
        return False


def _in_container() -> bool:
    if os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv"):
        return True
    try:
        with open("/proc/1/cgroup") as f:
            return any(x in f.read() for x in ("docker", "containerd", "kubepods", "lxc"))
    except OSError:
        return False


# ------------------------------------------------------------------ individual checks
def check_resources(svc: dict) -> dict:
    from . import resource_policy
    try:
        result = resource_policy.status(svc)
    except (OSError, ValueError, service.ServiceError, subprocess.SubprocessError):
        result = {"effective": False, "detail": "priority could not be verified"}
    pressure = resource_policy.memory_state()
    detail = result["detail"] + "; memory=" + pressure + "; scheduling is conditional, no uptime guarantee"
    return _c("resources", OK if result["effective"] and pressure == "observed_available" else WARN, detail,
              "" if result["effective"] else
              "agentj service install; CPU / IO / memory delegation may be unavailable. "
              "后台任务仍用 nice 降权 / work still uses nice; no root change is made")


def check_version(st=None) -> dict:
    edits = None
    if st is not None:
        with contextlib.suppress(Exception):   # chairman 12-15: an upgrade replaced the owner's local edits (a copy was kept)
            from . import self_unlock
            edits = self_unlock.edits_notice(st, __version__) if st.exists() else None
    return _c("version", OK, f"{DIST} {__version__}", *([edits] if edits else []))


def check_websockets() -> dict:
    from websockets import __version__
    return _c("websockets", OK, f"websockets {__version__}")


def check_python() -> dict:
    v = ".".join(map(str, sys.version_info[:3]))
    where = tilde(sys.prefix)
    if sys.version_info < (3, 11):
        return _c("python", FAIL, f"Python {v} ({where})", "需要 Python ≥ 3.11 / needs Python 3.11+: `uv tool install --python 3.13 …`")
    return _c("python", OK, f"Python {v} · {where}")


def check_platform() -> dict:
    if sys.platform.startswith("linux"):
        return _c("platform", OK, f"Linux {_pf.machine()}" + (" (WSL2)" if _is_wsl() else ""))
    if sys.platform == "darwin":
        return _c("platform", OK, f"macOS {_pf.mac_ver()[0] or ''} {_pf.machine()}".replace("  ", " "))
    if sys.platform.startswith(("win", "cygwin", "msys")):
        return _c("platform", FAIL, f"{sys.platform}", "Windows：请在 WSL2 里安装和运行 / Windows: use WSL2")
    return _c("platform", WARN, sys.platform, "未测试的系统 / untested OS (Linux, macOS, WSL2 are supported)")


def check_keep_awake() -> dict:
    from . import keep_awake
    r = keep_awake.status()
    return _c("keep-awake", OK if r.get("awake") is True else WARN,
              "主机自动休眠已禁用（接电源）/ Host idle sleep disabled (AC)" if r.get("awake") is True else
              "主机可能休眠或无法确认 / Host may sleep or policy is unknown",
              "agentj keep-awake status --json · agentj keep-awake setup; " + (r.get("guidance") or keep_awake.LIMITS)
              + (" ⚠ " + keep_awake.REMIND["zh"] + " / " + keep_awake.REMIND["en"] if r.get("system") == "macos" and r.get("lid_awake") else ""))


def check_browser(st: State) -> dict:
    """P114: Agent J's own browser. Never FAIL — a missing browser only pauses browser work (ADR-A194 §1)."""
    from . import browser, browser_sites
    try:
        r = browser.status(st)
        sites = browser_sites.summary(st)
    except Exception as e:  # noqa: BLE001 — a doctor row must not crash the doctor
        return _c("browser", WARN, f"无法读取 / unreadable ({_why(e)})", "agentj browser status --json")
    if r["state"] == "disabled":
        return _c("browser", OK, "已关闭（主人设置）/ turned off by the owner", "agentj browser enable")
    need = [x["site"] for x in sites if x["status"] == "auth_required"]
    if r["state"] == "ready":
        return _c("browser", WARN if need else OK,
                  f"运行中，{len(sites)} 个网站" + (f"，待登录：{', '.join(need)}" if need else "") + f" / running, {len(sites)} site(s)"
                  + (f", sign-in needed: {', '.join(need)}" if need else ""),
                  "说「早上好」或 agentj browser login <site> / say good morning" if need else "")
    return _c("browser", WARN, "需要处理 / attention: " + ", ".join(r.get("attention") or ["unknown"]),
              "; ".join(r.get("hints") or []) or "agentj browser setup")


UNVERIFIABLE = ("在 Agent 的隔离环境里看不到主机状态，无法在这里核对 / inside the Agent's isolated environment the host's state is "
                "hidden, so it cannot be checked here")
UNVERIFIABLE_HINT = ("请主人在手机上看版本，或在隔离外（Agent J 主机终端）运行 agentj doctor / ask the owner to check the version on the "
                     "phone, or run agentj doctor outside the fence (a terminal on the Agent J host)")


def _unverifiable(cid: str) -> dict:
    return {**_c(cid, WARN, UNVERIFIABLE, UNVERIFIABLE_HINT), "unverifiable": True}


def _fenced() -> bool:
    from . import fence
    return fence.inside()


_LIST_CHECKS = frozenset(("check_asr", "check_preferences", "check_main_identity"))
_CHECK_IDS = {"check_harness_setup": "first-setup", "check_session_mode": "session", "check_jev_key": "jev",
              "check_onboarding": "onboard", "check_migration": "migrate", "check_heartbeat_prompt": "heartbeat-template",
              "check_main_identity": "main-core", "check_preferences": "config"}


def _denied(cid: str, e: PermissionError) -> dict:
    if _fenced():
        return _unverifiable(cid)
    return _c(cid, FAIL if cid in update.UPGRADE_CHECKS else WARN, "读不了：没有权限 / cannot read: permission denied",
              f"ls -ld {tilde(str(e.filename))}" if e.filename else "")


def _tolerant(name: str, fn):
    import functools
    cid = _CHECK_IDS.get(name) or name.removeprefix("check_").replace("_", "-" if name in (
        "check_keep_awake", "check_upgrade_restart", "check_login_session", "check_service_environment",
        "check_launchd_environment", "check_shared_controls", "check_local_files", "check_first_run") else "_")

    @functools.wraps(fn)
    def checked(*a, **k):
        try:
            return fn(*a, **k)
        except PermissionError as e:
            return [_denied(cid, e)] if name in _LIST_CHECKS else _denied(cid, e)
    return checked


def check_state(st: State) -> dict:
    if _fenced():
        return _unverifiable("state")
    try:
        present = st.exists()
    except PermissionError as e:
        return _c("state", FAIL, "权限不对 / permission denied", f"chmod 700 {tilde(str(st.root))}; files 600 ({tilde(str(e.filename or e))})")
    if not present:
        return _c("state", FAIL, f"没初始化 / not initialised ({tilde(str(st.root))})", "agentj init")
    try:
        st.check_perms()
    except PermissionError as e:
        return _c("state", FAIL, "权限不对 / wrong permissions", f"chmod 700 {tilde(str(st.root))}; files 600 ({tilde(str(e))})")
    return _c("state", OK, f"{tilde(str(st.root))} · 通道 / channel {st.config().get('channel')}")


def _relay_url(st: State) -> str:
    try:
        return st.config().get("relay") or DEFAULT_RELAY
    except (OSError, ValueError):
        return DEFAULT_RELAY


def probe_relay(relay: str, timeout: float = NET_TIMEOUT, net: list | None = None) -> tuple[bool, str]:
    """A device socket on a random channel nobody owns: the relay answers with {"t":"host","up":false}. Nothing is paired,
    nothing is stored, no host is involved."""
    from websockets.sync.client import connect
    ch = wire.b64u(os.urandom(16))
    url = f"{relay.rstrip('/')}/v1/dev/{ch}"
    up = 0
    try:
        with connect(url, open_timeout=timeout, close_timeout=2, max_size=2**12) as ws:
            up = 1
            first = ws.recv(timeout=timeout)
    except Exception as e:  # noqa: BLE001 — any failure is "not reachable"; the kind is enough
        # 0373 N1: net (→ unreachable) = allow-list, before the handshake completed; TLS / any other error: no
        if net is not None and not up and not isinstance(e, ssl.SSLError) and (
                isinstance(e, (TimeoutError, ConnectionError, socket.gaierror))
                or isinstance(e, OSError) and e.errno in (errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN, errno.EHOSTDOWN)):
            net.append(1)
        return False, proxy.relay_failure(e, url)
    try:
        m = json.loads(first)
    except (TypeError, ValueError):
        return False, "unexpected_answer"
    return (True, "ok") if isinstance(m, dict) and m.get("t") == "host" else (False, "unexpected_answer")


def probe_host_leg(st: State, relay: str, timeout: float = NET_TIMEOUT) -> tuple[bool, dict | None]:
    """P317: the Agent J host's own signed host leg — identity files agree (the channel is the signing key's), then a short
    host socket: challenge → signed auth (+ seat certificate) → the relay's `ok`, closed at once. Never while serve's link
    is up (an authenticated host socket replaces the current one). The key stays in this process; nothing is printed."""
    from websockets.sync.client import connect
    from . import relaydiag, seatcert
    try:
        cfg, sk = st.config(), st.signing_key()
    except (OSError, ValueError) as e:
        return False, {"phase": "seat", "why": "error", "code": None, "http": None, "kind": type(e).__name__}
    channel = cfg.get("channel")
    if wire.channel_id(st._ed_pub(sk)) != channel:
        return False, {"phase": "auth", "why": "identity", "code": None, "http": None, "kind": "channel_mismatch"}
    phase = "seat"
    try:
        cert = seatcert.SeatCert(st, relay).cert()
        phase = "connect"
        with connect(f"{relay.rstrip('/')}/v1/host/{channel}", open_timeout=timeout, close_timeout=2, max_size=2**12) as ws:
            phase = "auth"
            msg = json.loads(ws.recv(timeout=timeout))
            n = msg.get("n") if isinstance(msg, dict) and msg.get("t") == "challenge" else None
            if not isinstance(n, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", n):
                raise ValueError("bad challenge")
            auth = {"t": "auth", "pk": wire.b64u(st._ed_pub(sk)),
                    "sig": wire.b64u(sk.sign(f"agentjarvis-relay-auth-v1\n{channel}\n{n}".encode()))}
            if cert:
                auth["cert"] = cert
            ws.send(json.dumps(auth))
            ok = json.loads(ws.recv(timeout=timeout))
            if not isinstance(ok, dict) or ok.get("t") != "ok":
                raise ValueError("relay refused auth")
        return True, None
    except Exception as e:  # noqa: BLE001 — any failure is a finding; relaydiag keeps it to phase / reason / close code
        return False, relaydiag.classify(e, phase)


REPLACED_HINT = ("同一身份只能有一个 Agent J 在线：本机只留一个 agentj serve（pgrep -af 'agentj serve'）；另一台 Agent J 主机若是复制 / 迁移过来的，"
                 "先关掉其中一台的 Agent J / one identity, one live Agent J: keep exactly one `agentj serve` here, and if another "
                 "computer was cloned or migrated from this one, stop Agent J on one of them")


def _clone_row(st: State, res: dict | None) -> tuple[str, str, str] | None:
    """clone-guard 1206: this state is a copy from another computer (serve says "cloned", or no serve and the record says
    so), or the relay refused this host because another computer's copy holds the channel (close 4008)."""
    from . import clone_guard, relaydiag
    if res.get("relay_state") == "cloned" if isinstance(res, dict) else clone_guard.check(st, record_missing=False)["state"] == "cloned":
        return (FAIL, "这份 Agent J 是从另一台 Agent J 主机复制来的 / this copy of Agent J came from another computer",
                f"{clone_guard.NEW_HOST}：在这台 Agent J 主机上重新配对成新主机，或回到原来那台使用 / pair this computer as a new host, "
                f"or use the original computer · {' / '.join(clone_guard.MOVE)}")
    if isinstance(res, dict) and res.get("relay_duplicate"):
        return FAIL, relaydiag.text2({"phase": "auth", "why": "duplicate"}), clone_guard.DUP_HINT
    return None


def _host_leg(st: State, relay: str) -> tuple[str, str, str]:
    """P317: (status, summary part, hint) for the host leg. A running serve with its link up is the answer itself; a serve
    that is down says where its own attempts stick (relay_last), and a fresh signed probe tells a credential / network fault
    from one inside serve."""
    from . import relaydiag
    if _fenced() or not st.exists():
        return OK, "", ""
    res = _serve_status(st)
    if clone := _clone_row(st, res):      # a copy never probes: a signed probe would replace the original
        return clone
    rep = res.get("relay_replaced") if isinstance(res, dict) else None
    if isinstance(rep, dict):            # flap-1206: "up" between kicks — the link is real but another copy keeps taking it
        return (FAIL, f"主机腿反复被顶替（{int(rep.get('count') or 0)} 次）/ host leg replaced again and again: "
                + relaydiag.text2({"phase": "up", "why": "replaced"}), REPLACED_HINT)
    if isinstance(res, dict) and res.get("relay_up"):
        return OK, "主机腿已连上 / host leg up", ""
    if isinstance(res, dict) and res.get("relay_state") == "seat":   # the seat row says what to do
        return WARN, "主机腿：等席位证书 / host leg: waiting for a seat certificate", "看 doctor 的 seat 行 / see the seat row"
    serve_says = relaydiag.text2(res.get("relay_last")) if isinstance(res, dict) else ""
    ok, d = probe_host_leg(st, relay)
    if not ok and d["why"] == "seat":      # not bound / no seat yet (a fresh install): the seat row is the fault, not the relay
        return WARN, "主机腿 / host leg: " + relaydiag.text2(d), "看 doctor 的 seat 行 / see the seat row"
    if ok:
        if serve_says:
            return WARN, (f"主机腿：本次签名探测能连上，但后台服务的连接卡在 / host leg: a signed probe connects, but the service's "
                          f"own link is stuck at: {serve_says}"), "agentj doctor --reconnect"
        return OK, "主机腿签名认证 ok / host leg signed auth ok", ""
    hint = {"identity": "agentj doctor --json 发给客服；不要自己删状态目录 / send `agentj doctor --json` to support; "
                        "do not delete the state directory",
            "replaced": REPLACED_HINT,
            "limit": "同一出口 IP 连接太多，稍后再试 / too many connections from this IP, retry later",
            "tls": "检查代理 / 抓包软件与系统证书 / check proxies, TLS interception, system certificates"}.get(d["why"], "agentj doctor --reconnect")
    return FAIL, "主机腿 / host leg ✗ " + relaydiag.text2(d) + (f" · 后台服务 / service: {serve_says}" if serve_says else ""), hint


def check_relay(st: State) -> dict:
    relay = _relay_url(st)
    net = []
    ok, why = probe_relay(relay, net=net)
    if ok:
        selected = proxy.relay_summary(relay)
        try:
            status, leg, hint = _host_leg(st, relay)
        except Exception as e:  # noqa: BLE001 — a doctor row, never a crash
            status, leg, hint = WARN, f"主机腿：检查失败 / host leg: check failed ({_why(e)})", ""
        row = _c("relay", status, f"{relay} (TLS + WebSocket)" + (f" · proxy / 代理 {selected}" if selected else "")
                 + (f" · {leg}" if leg else ""), hint)
        return {**row, "relay_reason": "host_leg"} if status == FAIL else row
    return {**_c("relay", FAIL, f"{relay} 连不上 / unreachable ({why})",     # 0373: RELAY_REASONS
                 "检查网络和代理（HTTPS_PROXY）；有防火墙的话要放行 wss:// / check network, proxy, firewall (wss://)"),
            "relay_reason": "unreachable" if net else "probe_failed"}


def _http(url: str, data: bytes | None, timeout: float) -> int:
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    req = urllib.request.Request(url, data=data, method="POST" if data is not None else "GET",
                                 headers={"content-type": "application/json", "user-agent": cloud.AGENT})
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=timeout) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def _http_retry(url, data):
    """A read-only probe gets one retry for 5xx/timeout, never a binding repair."""
    for attempt in range(2):
        try:
            code = _http(url, data, NET_TIMEOUT)
        except (TimeoutError, urllib.error.URLError) as exc:
            timeout = isinstance(exc, TimeoutError) or isinstance(getattr(exc, 'reason', None), TimeoutError)
            if timeout and attempt == 0:
                continue
            if timeout:
                return None
            raise
        if 500 <= code <= 599:
            if attempt == 0:
                continue
            return None
        return code


def _server_unavailable():
    return {**_c('dashboard', WARN,
                '服务端暂时不可用，稍后再次检查；本次无法验证账户连接 / '
                'Server temporarily unavailable; retry later. Account connection could not be verified.', ''),
            'server_unavailable': True}


def check_dashboard(st: State) -> dict:
    try:
        api, app = cloud.api_url(st), cloud.app_url(st)
    except cloud.CloudError:
        return _c("dashboard", FAIL, "服务器 / 账号后台地址不是 https:// / not https://", "检查 config.json / AGENTJ_API_URL")
    try:
        code = _http_retry(api.rstrip("/") + "/v1/host/poll", b"{}")
    except Exception as e:  # noqa: BLE001
        return _c("dashboard", FAIL, f"{api} 连不上 / unreachable ({_why(e)})", "检查网络 / 代理 / check network, proxy")
    if code is None:
        return _server_unavailable()
    if code != 400:
        return _c("dashboard", FAIL, f"{api} 答复异常 / unexpected answer (HTTP {code})",
                  "Agent J 服务器暂时不可用，稍后再试 / the Agent J server is unavailable, retry later")
    try:
        app_code = _http_retry(app, None)
    except Exception as e:  # noqa: BLE001
        return _c("dashboard", WARN, f"服务器 ok · 账号后台 {app} 连不上 / account dashboard unreachable ({_why(e)})", "")
    if app_code is None:
        return _server_unavailable()
    if app_code >= 500:
        return _c("dashboard", WARN, f"服务器 ok · 账号后台 / account dashboard {app} HTTP {app_code}", "")
    return _c("dashboard", OK, f"服务器 / server {api} · 账号后台 / account dashboard {app}")


AGENT_LABEL = {"claude": "Claude Code", "codex": "Codex", "opencode": "OpenCode", "kimi": "Kimi Code", "qwen": "Qwen Code", "dsh": "DeepSeek Harness"}
BIN_ENV = harness.BIN_ENV
# one implementation for doctor and `agentj agent detect` (existence checks only, never content)
_agent_bin, _version_of = harness.agent_bin, harness.version_of
_claude_login, _codex_login, _opencode_login = harness.claude_login, harness.codex_login, harness.opencode_login


def _login(k: str) -> tuple[str, str]:
    return harness.login_of(k) if k in ("kimi", "qwen", "dsh") else {"claude": _claude_login, "codex": _codex_login, "opencode": _opencode_login}[k]()


def check_agent(st: State) -> dict:
    if _fenced() and not st.exists():
        return _unverifiable("agent")
    c = st.agent_config() if st.exists() else None
    if not c:
        return _c("agent", WARN, "还没接 Agent / no Agent configured", "agentj agent claude --dir <folder>   (or: codex / opencode)")
    if not os.path.isdir(c["dir"]):
        return _c("agent", FAIL, f"{AGENT_LABEL[c['kind']]} · 目录不存在 / folder missing {tilde(c['dir'])}",
                  f"agentj agent {c['kind']} --dir <folder>")
    if c["kind"] == "opencode" and c.get("session_mode") == "shared" and c.get("shared_opencode_port") and (why := _owner_attach(st, c)):
        from . import shared
        return _c("agent", FAIL, f"OpenCode · {tilde(c['dir'])} · 接不上你自己开的 OpenCode：{shared.owner_why(c, why, 'zh')} / "
                  f"your own OpenCode cannot be attached: {shared.owner_why(c, why, 'en')}", shared.owner_back(c))
    fz = "shared (native owner session; outside independent fence)" if c.get("session_mode") == "shared" else "fenced" if c.get("fence", True) else "isolation off"
    if c.get("fence", True) and c.get("docker"):
        return _c("agent", WARN, f"{AGENT_LABEL[c['kind']]} · {tilde(c['dir'])} · fenced, docker allowed (--allow-docker): "
                  "容器引擎能挂载整台Agent J 主机的文件 / the container engine can mount every file", f"agentj agent {c['kind']} --dir <folder>  (docker hidden again)")
    return _c("agent", OK, f"{AGENT_LABEL[c['kind']]} · {tilde(c['dir'])} · {fz}")


def _owner_attach(st: State, c: dict) -> str | None:
    """The attach the next phone message will make on the owner's own server, really asked (no turn). None = it works. The
    service's own password first; when only this terminal has one, or it is refused, the service's own state decides."""
    from . import opencode_start
    from .agent_opencode import Client
    port, names_ = c["shared_opencode_port"], ("OPENCODE_SERVER_PASSWORD", "OPENCODE_SERVER_USERNAME")
    if type(port) is not int or not 1 <= port <= 65535:
        return "owner_port"
    if c.get("high_risk_warnings"):
        return "owner_risk"
    env = {}
    with contextlib.suppress(service.ServiceError, OSError):
        env = service.private_env(service.env_file(service.name()), names_)
    mine = not env and {k: os.environ[k] for k in names_ if os.environ.get(k)}
    env = env or mine
    why = asyncio.run(opencode_start._answers(Client(port, env.get(names_[0], ""), env.get(names_[1], "opencode")),
                                              str(c.get("shared_session_id") or ""), None, c["dir"]))
    live = (_serve_status(st) or {}).get("harness_readiness") or {}
    if why == "owner_password" and live.get("ready") is True:
        return None
    return why or ("owner_password" if mine and live.get("code") == "owner_password" else None)


def check_opencode(st: State) -> dict | None:
    """Starts OpenCode once, like the next message; the phone's words (startup_help.WHY)."""
    c = st.agent_config() if st.exists() else None
    if not c or c["kind"] != "opencode" or c.get("session_mode") == "shared" and c.get("shared_opencode_port") or not os.path.isdir(c["dir"]):
        return None
    from . import opencode_start, startup_help
    if c["fence"] and fence.problem(st, c["dir"]):
        return None  # the isolation row says it
    live = (_serve_status(st) or {}).get("harness_readiness") or {}
    if live.get("ready") is not True:
        why, at = opencode_start.trouble(st, c)
        last = why or live.get("code")
        if why or last in startup_help.WHY and last != "plugin":  # WARN: starts now, not for the last message
            zh, en, line, note, note_en = startup_help.why(last, at)
            return _c("opencode", FAIL if why else WARN, f"{'' if why else '上次 / last time: '}{zh} / {en}", f"{line}   {note} {note_en}")
    return _c("opencode", OK, "OpenCode 能启动 / starts")


def check_harness_setup(st: State) -> dict | None:
    """P219: nothing on the Agent J host will stop the Agent's first message at a terminal prompt nobody sees — the harness's
    one-time questions answered for the working folder, Claude Code startable as this user, the fence's tools present."""
    from . import harness_setup
    c = st.agent_config() if st.exists() else None
    if not c or not os.path.isdir(c["dir"]):
        return None
    bad, fix = [], []
    if c["kind"] == "claude":
        s = harness_setup.claude_status(c["dir"])
        if s["onboarding"] is not True:
            bad.append("Claude Code 首次引导未完成 / onboarding not finished")
        if s["trusted"] is not True:
            bad.append("工作目录未被 Claude Code 信任 / working folder not trusted")
        if s["onboarding"] is not True or s["trusted"] is not True:
            fix.append(f"agentj agent claude --dir {tilde(c['dir'])}")
        if s["root_bypass"]:
            bad.append("以 root 运行且设置了 bypassPermissions：Claude Code 会拒绝启动，Agent J 改用普通权限模式 / root + "
                       "bypassPermissions: Claude Code refuses it; Agent J starts it with --permission-mode default")
            fix.append("用普通用户运行 Agent J，或从 ~/.claude/settings.json 去掉 defaultMode / run as a normal user")
    elif c["kind"] == "codex":
        if harness_setup.codex_trusted(c["dir"]) is not True:
            bad.append("工作目录未被 Codex 信任 / working folder not trusted by Codex")
            fix.append(f"agentj agent codex --dir {tilde(c['dir'])}")
    deps = harness_setup.fence_deps()
    if c["kind"] == "claude" and deps and not deps.get("socat"):
        bad.append("缺 socat（Claude Code 自带沙箱要用）/ socat missing (Claude Code's own sandbox)")
        fix.append(harness_setup.install_hint(["socat"]))
    if not bad:
        return _c("first-setup", OK, "首次设置已完成，后台不会停在终端确认 / one-time setup done: no terminal prompt in the background")
    return _c("first-setup", WARN, "；".join(bad), " · ".join(dict.fromkeys(f for f in fix if f)))


def check_codex_shared(st: State) -> dict | None:
    """P51: what the first phone message will do in Codex shared mode (never a dead end)."""
    c = st.agent_config() if st.exists() else None
    if not c or c.get("kind") != "codex" or c.get("session_mode") != "shared" or not os.path.isdir(c["dir"]):
        return None
    from . import shared_codex
    sid = shared_codex.effective_pin(st, c.get("shared_session_id")) or st.agent_session("codex") or ""
    if not sid and shared_codex.clear_pending(st, c.get("shared_session_id") or ""):
        return _c("codex_shared", OK, "Codex 共享：手机刚开了新对话，下一条消息新开 Codex 会话 / "
                  "the phone started a new conversation; the next message opens a new Codex thread")
    if sid:
        try:
            path = shared_codex.selected_rollout(c["dir"], sid)
            meta = shared_codex.first_meta(path) or {}
            if os.path.realpath(meta.get("cwd") or "") != os.path.realpath(c["dir"]):
                raise shared_codex.Refusal("wrong thread/project")
            _, ctx, active = shared_codex.scan(path)
        except (OSError, ValueError) as e:
            if getattr(e, "missing", False):
                rows = shared_codex.candidates(c["dir"], {sid}, shared_codex.HEAL_CHOICES)
                nxt, how = shared_codex.heal_pick(rows)
                then = (f"手机下一条消息会改接 {nxt[:8]} / the next phone message follows {nxt[:8]}" if nxt else
                        "手机下一条消息会弹卡让你选接哪个 / the next phone message asks which thread to follow" if how == "ambiguous"
                        else "手机下一条消息会新开一个 / the next phone message starts a new one")
                return _c("codex_shared", WARN, f"Codex 共享：共享会话找不到了（{sid[:8]} 在这台Agent J 主机上已经没有记录）；{then} / "
                          f"the shared session {sid[:8]} no longer exists on the Agent J host",
                          "想指定：`agentj config set agent.shared_session_id <会话 ID>` / to choose: "
                          "`agentj config set agent.shared_session_id <thread ID>`")
            zh, en = shared_codex.REASONS.get(shared_codex.brief(e), ("所选会话不可用。", "The selected thread is unavailable."))
            return _c("codex_shared", WARN, f"Codex 共享：{zh}手机第一条消息会新开一个 Codex 会话 / {en} The first phone message starts a new Codex session",
                      "Agent J 主机上 `codex resume` 选好会话后在设置里填它的 ID；或者不管它 / pick a thread on the Agent J host, or leave it")
        busy = "；Agent J 主机上正在回答，手机消息会排队 / desktop turn running, phone messages queue" if active else ""
        perms = "" if ctx else "；还没有完整一轮，按你的 Codex 默认权限 / no completed turn yet, your Codex defaults apply"
        return _c("codex_shared", OK, f"Codex 共享：接续会话 {sid[:8]}{busy}{perms} / continuing thread {sid[:8]}")
    found = shared_codex.discover(c["dir"])
    if found:
        return _c("codex_shared", OK, f"Codex 共享：没指定会话，接续这个目录最近的 {found[:8]} / no thread selected; continuing the newest one here ({found[:8]})")
    return _c("codex_shared", WARN, "Codex 共享：这个目录还没有 Codex 会话，手机第一条消息会新开一个 / "
              "no Codex thread in this folder yet; the first phone message starts one",
              f"想接着Agent J 主机上的会话：在 {tilde(c['dir'])} 里先跑一次 `codex` / to share a desktop session, run `codex` in that folder first")


def check_codex_perm(st: State) -> dict | None:
    """F30 (ADR-A175): where the main Codex Agent's permissions come from; a sandbox_mode written inside a [table]."""
    from . import codex_perm
    try:
        return codex_perm.doctor_row(st)
    except Exception as e:  # noqa: BLE001 — a row, never a crash
        return _c("codex_perm", WARN, f"Codex 权限：检查失败（{_why(e)}）/ Codex permissions: check failed")


def check_session_mode(st: State) -> dict | None:
    """P174: an install from before the independent default whose keep-shared migration has not run yet — it stays on
    shared (never moved silently) until `agentj config migrate` or the next serve start writes it down. None otherwise."""
    c = st.agent_config() if st.exists() else None
    if not c:
        return None
    from . import session_choice
    try:
        if not session_choice.legacy_shared(st):
            return None
    except Exception:  # noqa: BLE001 — a row, never a crash
        return None
    return _c("session", WARN, "会话模式保持「共享」（升级前的默认），还没写进设置文件 / session mode stays shared (the default "
              "before this version); not written to your settings yet",
              "agentj service restart（或 agentj config migrate）· 想改成独立会话：agentj config set agent.session_mode "
              "independent / to switch to an independent session: agentj config set agent.session_mode independent")


def check_shared_inbound(st: State, *, read_only: bool = False) -> dict | None:
    """P127: the crossSessionInbound value Claude Code really uses in the shared folder (managed > local > project > user)."""
    c = st.agent_config() if st.exists() else None
    if not c or c.get("kind") != "claude" or c.get("session_mode", "independent") != "shared":
        return None
    from . import claude_inbound
    directory = c.get("dir")
    try:
        if not read_only:
            claude_inbound.ensure_shared_default(st, c)
    except (OSError, ValueError):
        return _c("shared_inbound", FAIL, "Claude settings could not be safely verified", "agentj config claude-inbound status")
    reason = claude_inbound.hold_reason(directory)
    if reason is None:
        layer = claude_inbound.effective(directory)[0]
        return _c("shared_inbound", OK, claude_inbound.diagnostic(st))
    text = claude_inbound.reason_text(reason, "zh") + " / " + claude_inbound.reason_text(reason, "en")
    if reason == "stale":
        return _c("shared_inbound", WARN, text, "在Agent J 主机上对该 Claude Code 会话执行 /clear 或新开会话 / Run /clear or start a new session")
    if reason == "managed":
        return _c("shared_inbound", FAIL, text, "Agent J 不改组织策略 / Agent J never changes managed policy")
    return _c("shared_inbound", FAIL, text, "agentj config claude-inbound on")


def check_shared_hooks(st: State, *, read_only: bool = False) -> dict | None:
    """A5 (P139): Agent J's approval hooks still in the shared session's settings file (the session can edit it). Missing
    entries are put back here too (serve also checks every 20 s and tells the phone)."""
    c = st.agent_config() if st.exists() else None
    if not c or c.get("kind") not in ("claude", "codex") or c.get("session_mode", "independent") != "shared":
        return None
    from . import shared_hook
    family = c["kind"]
    chan = shared_hook.channel_path(st.root, family)
    if not chan.exists():
        return None                                  # serve has not attached the shared session yet: nothing installed
    try:
        gone = shared_hook.missing(c.get("dir"), chan, family)
        if gone and not read_only:
            shared_hook.install(c.get("dir"), chan, family)
    except (OSError, ValueError):
        return _c("shared_hooks", FAIL, "手机审批钩子不在位且无法恢复 / Agent J's approval hooks are missing and could not be "
                  "restored", "agentj service restart")
    if gone and read_only:
        return _c("shared_hooks", WARN, "手机审批钩子缺失 / Approval hooks are missing (read-only; no repair)", "agentj doctor")
    if gone:
        st.log("shared_hook_restored", events=",".join(gone)[:200], by="doctor")
        return _c("shared_hooks", WARN, "手机审批钩子被改掉了（" + ", ".join(gone)[:60] + "），已恢复 / Agent J's approval hooks "
                  "were removed from the shared session's settings; restored", "如果不是你改的，留意这个会话在做什么 / if you did "
                  "not do this, check what that session is doing")
    return _c("shared_hooks", OK, "手机审批钩子在位 / Agent J's approval hooks are in place")


def check_shared_statusline(st: State) -> dict | None:
    """P127: is the phone meter tap in the status line Claude Code really uses for the shared folder?"""
    c = st.agent_config() if st.exists() else None
    if not c or c.get("kind") != "claude" or c.get("session_mode", "independent") != "shared":
        return None
    from . import claude_statusline
    try:
        why = claude_statusline.shadow(c.get("dir"))
        explicit = claude_statusline.load_meta().get("explicit")
    except (OSError, ValueError):
        return _c("shared_statusline", WARN, "Claude 状态栏设置无法核实 / Claude status-line settings could not be verified",
                  "agentj config claude-statusline status")
    if why is None:
        return _c("shared_statusline", OK, "手机额度条/水位已接上 Claude 状态栏 / Phone usage meter tapped from Claude's status line")
    if why == "off" and explicit == "off":
        return _c("shared_statusline", OK, "手机额度条/水位已由主人关闭 / Phone usage meter turned off by the owner",
                  "agentj config claude-statusline on")
    zh, en = claude_statusline.SHADOW_TEXT[why]
    if why == "managed":
        return _c("shared_statusline", WARN, zh + " / " + en, "Agent J 不改组织策略 / Agent J never changes managed policy")
    return _c("shared_statusline", WARN, zh + " / " + en, "agentj config claude-statusline on")


def _codex_cli_version(svc: dict) -> str | None:
    """The version of the `codex` Agent J runs (same resolution as check_agent_cli), None = not found / does not run."""
    from .binaries import resolve
    from . import codex_daemon
    try:
        exe = resolve("codex", service.effective_binary_environment(svc))["path"] if svc.get("installed") else _agent_bin("codex")
    except (OSError, service.ServiceError):
        return None
    return codex_daemon.version_of(_version_of(exe)) if exe else None


def check_codex_daemon(st: State, svc: dict) -> dict | None:
    """#461f: the owner's shared Codex app-server daemon updates itself (measured 0.166.0: `daemon pid-update-loop`), so it
    can run another Codex than the CLI Agent J starts (customer: CLI 0.160.0, daemon 0.166.0). Named, with the fix; no row
    when there is no daemon. Read-only: the running version from one `initialize`, else the managed release link."""
    c = st.agent_config() if st.exists() else None
    if not c or c.get("kind") != "codex":
        return None
    from . import codex_daemon
    daemon = codex_daemon.server_version() or codex_daemon.managed_version()
    if not daemon:
        return None
    cli = _codex_cli_version(svc)
    if not cli or cli == daemon:
        return _c("codex_daemon", OK, f"Codex 后台服务 / app-server daemon {daemon}" + (f" = CLI {cli}" if cli else ""))
    zh, zh_fix = codex_daemon.mismatch_text(cli, daemon, True)
    en, en_fix = codex_daemon.mismatch_text(cli, daemon, False)
    return _c("codex_daemon", WARN, f"{zh} / {en}", f"{zh_fix} / {en_fix}")


def _claude_mac_dual_install(env: dict) -> bool:
    """Native and npm Claude launchers may differ even with only one on launchd's PATH."""
    home = pathlib.Path(env.get("HOME") or pathlib.Path.home())
    native = home / ".local/bin/claude"
    if not native.is_file() or not os.access(native, os.X_OK):
        return False
    from .service_path import NPM_BIN_DIRS, npm_prefix_bin
    nvm = pathlib.Path(env.get("NVM_DIR") or (home / ".nvm"))
    candidates = [*(home / directory / "claude" for directory in NPM_BIN_DIRS),
                  *nvm.glob("versions/node/*/bin/claude")]
    custom = npm_prefix_bin(env, home, read_config=True)
    if custom:
        candidates.append(custom / "claude")
    for candidate in candidates:
        with contextlib.suppress(OSError):
            if candidate.is_file() and os.access(candidate, os.X_OK) and not candidate.samefile(native):
                return True
    return False


def _claude_alias_hint(ver) -> str:
    """Claude Code's `opus` / `sonnet` aliases mean 5.6 from 2.1.354 on. A hint only: the phone switches an older one by full id."""
    m = re.match(r"\s*v?(\d+)\.(\d+)\.(\d+)", str(ver or ""))
    if not m or tuple(map(int, m.groups())) >= (2, 1, 354):
        return ""
    return (" · 升级到 2.1.354 以上后，opus 别名就是 5.6；现在用完整 ID 也能切到 5.6 / From 2.1.354 on the opus alias means 5.6; "
            "until then the full id switches to 5.6")


def check_agent_cli(st: State, svc: dict) -> dict:
    c = st.agent_config() if st.exists() else None
    kinds = [c["kind"]] if c else ["claude", "codex", "opencode"]
    found = []
    try:
        binary_env = service.effective_binary_environment(svc)
    except (OSError, service.ServiceError):
        return _c("agent_cli", FAIL, "Invalid service binary environment", "Check AGENTJ_*_BIN path assignments only; never dump the env file")
    for k in kinds:
        from .binaries import resolve
        resolution = resolve(k, binary_env)
        if resolution["wrapper"] and not resolution["path"]:
            return _c("agent_cli", FAIL if c else WARN,
                      f"{AGENT_LABEL[k]}: mise/asdf wrapper has no unambiguous real executable; wrapper was not run",
                      f"Set {harness.BIN_ENV[k]} to the real executable, then run `agentj service install`")
        exe = resolution["path"] if svc.get("installed") else _agent_bin(k)
        if not exe:
            continue
        from . import olares_probe
        ver = harness.selected_version(k, exe) if olares_probe.required() else _version_of(exe)
        if ver is None:
            return _c("agent_cli", FAIL, f"{AGENT_LABEL[k]} {tilde(exe)} 运行失败 / does not run (`{k} --version`)",
                      f"重装 {AGENT_LABEL[k]} / reinstall {AGENT_LABEL[k]}")
        login, where = (harness.opencode_login(ver, c.get("model") if c and c.get("kind") == "opencode" else None, exe)
                        if k == "opencode" else _login(k))
        found.append((k, exe, ver, login, where))
    if not found:
        if c:
            return _c("agent_cli", FAIL, f"{AGENT_LABEL[c['kind']]} 不在 PATH / `{c['kind']}` not on PATH",
                      "安装后重开终端；装了服务的话重新 `agentj service install` 记下新 PATH / install it, then re-run "
                      "`agentj service install` so the service gets the new PATH")
        return _c("agent_cli", WARN, "没找到 claude / codex / opencode / none of `claude`, `codex`, `opencode` on PATH",
                  "安装 Claude Code（https://claude.com/claude-code）或 Codex；都用不了就装 OpenCode（install.md 第 3 步）/ "
                  "install Claude Code or Codex, or OpenCode (install.md Step 3)")
    k, exe, ver, login, where = found[0]
    s = f"{AGENT_LABEL[k]} {ver} · {tilde(os.path.abspath(exe))} · {where}"
    s += " · selection: " + resolve(k, binary_env)["reason"]
    if k == "claude":
        s += _claude_alias_hint(ver)
    if k == "claude" and c and c.get("session_mode") == "shared":
        s += " · 共享模式沿用Agent J 主机活会话的登录；服务无需另登录 / Shared mode uses the desktop session login; no separate service login needed"
        if service.platform() == "macos" and _claude_mac_dual_install(binary_env):
            return _c("agent_cli", WARN, s + " · 同时安装了原生版和 npm/NVM 版 Claude Code / Native and npm/NVM Claude Code are both installed",
                      "回原终端运行 `command -v claude` 查看终端用的版本，继续旧对话时沿用原启动命令 / "
                      "Run `command -v claude` in your original terminal and use the original launch command to resume")
        return _c("agent_cli", OK, s)
    if k == "claude":
        from . import claude_auth
        try:
            ready = claude_auth.available(svc=svc)
        except (OSError, service.ServiceError):
            ready = False
        if not ready and os.environ.get("CLAUDECODE") == "1":
            s += " · doctor runs inside Claude Code (its token is hidden from child commands)"
        return _c("agent_cli", OK if ready else WARN, s + " · service login " + ("available" if ready else "missing"),
                  "" if ready else service.token_hint(svc.get("name") or service.name()))
    if k == "opencode":
        from . import bailian
        for f in bailian.facts():
            s += (f" · 阿里百炼 {f['provider']}: key {f['key_env'] or '—'} " +
                  ("已存 / set" if f["key_set"] else "未存 / not set (agentj provider bailian → key card)"))
        from . import ark
        for f in ark.facts():
            s += (f" · 火山方舟 {f['provider']}: key {f['key_env'] or '—'} " +
                  ("已存 / set" if f["key_set"] else "未存 / not set (agentj provider ark → key card)"))
    old_wsl_opencode = False
    if k == "opencode":
        from . import opencode_install
        major = opencode_install.major(ver)
        if major is not None and major < opencode_install.MIN_MAJOR:
            old_wsl_opencode = service.platform() == "linux" and _is_wsl()
            s += " · " + opencode_install.upgrade_text(ver, "zh", wsl=old_wsl_opencode)
            s += " / " + opencode_install.upgrade_text(ver, "en", wsl=old_wsl_opencode)
        elif major is None and service.platform() == "linux" and _is_wsl():
            return _c("agent_cli", WARN, s + " · WSL 内的 OpenCode 版本未识别 / Unrecognized OpenCode version in WSL",
                      "在运行 Agent J 的 WSL 发行版中检查 `opencode --version` / Check `opencode --version` in Agent J's WSL distribution")
    if k == 'opencode' and harness.opencode_v2(ver):
        s += ' · v2 (/api)'                         # P60: supported (agent_opencode2); the live check below asks the server
    if k == "opencode" and c:
        from .names import ctl_call, ServeBusy
        try: auth = ctl_call(st, {'cmd':'opencode_auth'}, timeout=5) or {}
        except (OSError, ValueError, ServeBusy): auth = {}
        running = auth.get('running_version')
        if isinstance(running, str):
            s += f' · running OpenCode {running} / installed {ver}'
            if running != ver:
                s += ' · version differs; Agent J restarts its own connection before the next message'
        # P59: the last turn's failure class (401 / 403-region / quota / rate / model / network …), never its message
        fail = auth.get('last_failure') if isinstance(auth.get('last_failure'), dict) else {}
        from .agent_opencode import PROVIDER_NOTES
        reason = fail.get('reason') if fail.get('reason') in PROVIDER_NOTES else None
        if isinstance(auth.get('subagents'), dict):
            from .opencode_subagents import state_text
            s += ' · ' + state_text(auth['subagents'], 'zh') + ' / ' + state_text(auth['subagents'], 'en')
        if reason:
            code = fail.get('http_status') if type(fail.get('http_status')) is int else None
            s += f" · last turn failed: {reason}" + (f" (HTTP {code})" if code else "")
        if auth.get('known'):
            connected = auth.get('selected_connected')
            return _c('agent_cli', FAIL if connected is False or reason in ('login', 'no_key', 'region', 'balance', 'model', 'model_missing') else WARN,
                      s + (' · selected provider disconnected' if connected is False else ' · provider connection recorded; key validity unverified'),
                      (PROVIDER_NOTES[reason].replace('{provider}', '<provider>') + ' ' if reason else '') +
                      '优先使用 Claude Code。OpenCode /provider.connected 只证明已配置连接；核实选中 provider/model。换 key 后 Agent J 在下一条消息前自动重启它启动的 OpenCode，接着原对话（也可运行 agentj agent restart）；附着的Agent J 主机 OpenCode 要你自己重启。 / Prefer Claude Code. Connected is not a live key test. After a key change Agent J restarts its own OpenCode before the next message (or `agentj agent restart`); restart an attached desktop server yourself.')
        return _c('agent_cli', WARN, s + ' · runtime provider authentication unknown',
                  '优先使用 Claude Code；OpenCode 需运行中的 GET /provider.connected 才能确认所选连接。凭据文件或数据库存在不等于已登录；换 key 后 Agent J 会在下一条消息前自动重启它启动的 OpenCode。 / Prefer Claude Code; store existence is not authentication. Check the running provider connection; Agent J restarts its own OpenCode after a key change.')
    if k == "kimi":
        from . import agent_kimi
        f = agent_kimi.config_facts()
        if f["allow_rules"]:
            s += f" · ~/.kimi-code/config.toml: {f['allow_rules']} allow rule(s) run without a phone card"
        if login == WARN:
            return _c("agent_cli", FAIL if c else WARN, s, agent_kimi.login_text((c or {}).get("region"), "zh") + " / " +
                      agent_kimi.login_text((c or {}).get("region"), "en"))
    if k == "qwen":
        from . import agent_qwen
        f = agent_qwen.settings_facts()
        if f["allow_rules"]:
            s += f" · ~/.qwen/settings.json: {f['allow_rules']} permissions.allow rule(s) run without a phone card"
        if login == WARN:
            return _c("agent_cli", FAIL if c else WARN, s, agent_qwen.login_text("zh") + " / " + agent_qwen.login_text("en"))
    if k == "dsh":
        from . import agent_dsh
        why = agent_dsh.config_problem()
        if why:
            return _c("agent_cli", FAIL, s + f" · ~/.dsh: {why}", agent_dsh.config_text(why, "zh") + " / " +
                      agent_dsh.config_text(why, "en"))
        if login == WARN:
            return _c("agent_cli", FAIL if c else WARN, s, agent_dsh.login_text("zh") + " / " + agent_dsh.login_text("en"))
    if login == WARN and k == "opencode":
        return _c("agent_cli", WARN if not c else FAIL, s, "人类在自己的终端运行 `opencode auth login` 存好模型服务的 key "
                  "（install.md 第 3 步）/ the human runs `opencode auth login` in their own terminal")
    if login == WARN:
        return _c("agent_cli", WARN if not c or k == "claude" else FAIL, s, f"运行 `{k}` 登录一次 / run `{k}` once and log in")
    if login == "env":
        # the login is only an environment variable of this shell: the background service (systemd / launchd) does not
        # get it, so the Agent may not be able to log in there. Name only, never the value. A Linux service env file the
        # human made (0600) counts as handled.
        unit = svc.get("name") or service.DEFAULT_UNIT
        if service.platform() == "linux" and os.path.exists(service.env_file(unit)):
            return _c("agent_cli", OK, s + " · 服务用环境文件 / the service uses its environment file")
        hint = (service.token_hint(unit) if k == "claude" else
                f"后台服务看不到这个终端里的环境变量：人类在自己的终端里运行 `{'codex login' if k == 'codex' else 'opencode auth login'}`"
                f" 存好登录，再运行 `agentj service install` / the background service cannot see this shell's variables: the "
                f"human runs `{'codex login' if k == 'codex' else 'opencode auth login'}` in their own terminal, then "
                "`agentj service install`")
        return _c("agent_cli", WARN, s + " — 只在这个终端的环境变量里，后台服务可能登录不了 / only an environment variable "
                  "in this shell: the background service may not be able to log in", hint)
    return _c("agent_cli", WARN if old_wsl_opencode else OK, s)


def codex_allow_rules() -> int:
    """How many `decision="allow"` prefix rules the human's Codex has (`$CODEX_HOME/rules/*.rules`): counted, never printed."""
    d = os.path.join(os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex"), "rules")
    n = 0
    try:
        names = sorted(os.listdir(d))[:50]
    except OSError:
        return 0
    for f in names:
        if f.endswith(".rules"):
            try:
                with open(os.path.join(d, f), encoding="utf-8", errors="replace") as fh:
                    n += sum(1 for ln in fh.read(1 << 20).splitlines()
                             if "prefix_rule" in ln and re.search(r'decision\s*=\s*"allow"', ln))
            except OSError:
                continue
    return n


def check_danger(st: State) -> dict:
    """The danger list (ADR-A47 / A49): built in; config.json can only add. Anything that tries to remove or switch it off is
    ignored — and said here."""
    from . import danger
    try:
        cfg = st.config() if st.exists() else {}
    except (OSError, ValueError):
        cfg = {}
    issues = danger.config_issues(cfg)
    extra = len(danger.parse_extra(cfg.get("danger_extra"))[0])
    c = st.agent_config() if st.exists() else None
    tail = ""
    if c and c["kind"] == "codex":
        n = codex_allow_rules()
        if n:   # Codex runs these outside its sandbox without asking anyone (its docs); a hook of ours cannot turn them into a card
            tail = (f"；但你的 Codex 有 {n} 条「总是允许」规则（$CODEX_HOME/rules），匹配的命令不经手机直接运行 / "
                    f"{n} Codex allow rule(s) run without the phone")
    if issues:
        return _c("danger", WARN, f"危险清单照常生效，配置里有 {len(issues)} 处被忽略 / ignored config: " + issues[0][:160],
                  "危险清单只能加严：用 danger_extra 添加规则，不能删减或关闭 / the list can only grow (danger_extra)")
    return _c("danger", WARN if tail else OK, f"花钱 / 删除 / 对外发送 / 改凭据 / 改价 永远手机逐条批准"
              + (f" + 本机附加 {extra} 条" if extra else "") + tail)


def _fence_row(status: str, summary: str, hint: str = "") -> dict:
    return {**_c("fence", status, summary, hint), "apparmor_restrict_userns": fence.apparmor_userns_policy()}


def check_fence(st: State, *, required: bool = False) -> dict:
    c = st.agent_config() if st.exists() else None
    if c and not c.get("fence", True) and not required:
        ro = fence.ro_problem(st, c["dir"]) if os.path.isdir(c.get("dir") or "") else "no_folder"
        return _fence_row(WARN, "主 Agent 隔离已关闭 / main Agent isolation is off" + (
            "" if ro is None else f"；只读挂载起不来（{ro}）/ read-only mounts unavailable ({ro})"),
                          "设置 → 安全 / Settings → Safety · agentj config set agent.isolation true")
    mac = sys.platform == "darwin"
    if not mac and not sys.platform.startswith("linux"):
        return _fence_row(FAIL if required or c else WARN, "不支持 / unsupported", "Linux / macOS / WSL2")
    owned_shared = bool(c and c.get("kind") == "opencode" and c.get("session_mode") == "shared" and not c.get("shared_opencode_port"))
    bad = FAIL if required or owned_shared else WARN   # A missing optional fence remains a warning; independent startup still refuses it.
    if mac and not os.access(fence.SANDBOX_EXEC, os.X_OK):
        return _fence_row(bad, "没有 /usr/bin/sandbox-exec / sandbox-exec missing",
                  "这台 Mac 缺系统自带的 sandbox-exec：请反馈 / report it (feedback); startup is refused unless the owner approves one launch with a passkey")
    if not mac and not fence.bwrap_exe():
        return {**_fence_row(bad, "没有 bubblewrap（bwrap） / bubblewrap missing",
                     _bwrap_hint() + ("\n" + fence.apparmor_hint() if fence.apparmor_userns_restricted() else "")), "reason": "no_bwrap"}
    workdir = c["dir"] if c and os.path.isdir(c["dir"]) else None
    if st.exists() and workdir:
        why = fence.problem(st, workdir)
    else:
        with tempfile.TemporaryDirectory() as d:     # not initialised / no folder yet: probe with throwaway state
            tst = State(pathlib.Path(d) / "s")
            tst.root.mkdir(mode=0o700)
            why = fence.problem(tst, d)
            fence._probe_cache.pop(f"{tst.root}|{d}", None)
    if why is None:
        if mac:
            return _fence_row(OK, "macOS 沙箱可用 / sandbox-exec works (SBPL profile)")
        if fence.SHARED_PROC[0]:
            return {**_fence_row(OK, "fence: shared-proc · bubblewrap 可用，沿用容器的 /proc：Agent 读不到状态目录、隔离外进程的环境变量和内存，"
                                     "发不了信号，但看得到它们的命令行 / bubblewrap works with the container's /proc: the Agent sees "
                                     "command lines of processes outside, never their environment, memory or the state directory",
                                 "命令行里不要放密钥（网页终端里正在跑的命令也看得到）/ keep secrets off command lines, web terminal included"),
                    "reason": None, "mode": "shared-proc"}
        return {**_fence_row(OK, "bubblewrap 可用 / bubblewrap works (unprivileged user namespaces)"), "reason": None}
    if mac:
        return _fence_row(bad, f"macOS 沙箱起不来 / sandbox-exec cannot start ({why})",
                  "Agent J 本身是不是在别的沙箱里运行（例如某个 Agent 的沙箱）？在你自己的终端里运行 / run agentj from your own "
                  "terminal, not from inside another sandbox")
    if _in_container():
        return _fence_row(bad, f"bubblewrap 起不来 / bubblewrap cannot start ({why}) — 在容器里 / inside a container",
                  "容器默认禁止用户命名空间：把主机装在虚拟机 / 云服务器本身上，而不是 Docker 里（或由你决定放宽容器的 seccomp）/ "
                  "containers block user namespaces: install the host on the VM / server itself, not inside Docker")
    if fence.apparmor_userns_restricted():
        return {**_fence_row(bad, f"bubblewrap 起不来且 AppArmor userns 限制开启 / bubblewrap probe failed with AppArmor userns restriction ({why})",
                     fence.apparmor_hint()), "reason": "apparmor_userns"}
    return {**_fence_row(bad, f"bubblewrap 起不来 / bubblewrap cannot start ({why})",
                 "检查用户命名空间内核支持及本机安全策略，再运行 agentj doctor --offline；不自动放宽系统策略。 / Check kernel user namespace support and local policy; rerun doctor. No policy changes are automatic."), "reason": why}


def isolation_preflight() -> dict:
    """Installer: actual fence probe, no customer state, network or privileged writes."""
    with tempfile.TemporaryDirectory() as d:
        st = State(pathlib.Path(d) / "s")
        st.root.mkdir(mode=0o700)
        return check_fence(st, required=True)


def check_passphrase(st: State) -> dict:
    if _fenced() and not st.exists():
        return _unverifiable("passphrase")
    if not st.exists():
        return _c("passphrase", WARN, "未设置 / not set", "agentj init, then agentj passphrase set")
    if gate.is_set(st):
        left = gate.lock_left(st)
        return _c("passphrase", OK, "已设置 / set" + (f" (locked {max(1, left // 60)} min)" if left else ""))
    from . import cloud
    if cloud.read_cloud(st):
        return _c("passphrase", OK, "未设置，账户页用通行密钥添加遥控器 / not set: add remotes on the account page with a passkey",
                  "可选，推荐设：别的Agent J 主机上批准新遥控器、在终端配对都要用 / optional, recommended (other computers, terminal pairing): agentj passphrase set")
    return _c("passphrase", WARN, "未设置 / not set", "agentj passphrase set   (自己在终端里输 / type it yourself, never via an agent)")


def check_harness(svc=None) -> dict:
    """`agentj agent detect` in one line: which harnesses are usable, and the install decision (seat setup §4.1)."""
    try:
        env = service.effective_binary_environment(svc or {})
    except (OSError, service.ServiceError):
        return _c("harness", FAIL, "Invalid saved binary paths", "Check only AGENTJ_*_BIN assignments")
    d = harness.detect(env)
    hint = {"none": "登录 Claude Code 或 Codex；都没有就装 OpenCode 并配好模型（install.md 第 3 步）/ log in to Claude Code or "
                    "Codex, or install OpenCode with a model (install.md Step 3)",
            "ask_owner": "多个可用：由人类决定接哪一个 / more than one usable: the human decides which one"}.get(d["decision"], "")
    installs = []
    for h in d["harnesses"]:
        for row in h.get("installations", []):
            installs.append(f"{h['name']}: {tilde(row['path'])} {row.get('version') or '—'}" + (" [Agent J uses this]" if row['selected'] else "") + (" [mise/asdf wrapper: never executed]" if row['wrapper'] else ""))
        if h.get("resolution", {}).get("wrapper"):
            hint += f"; {h['name']}: set {harness.BIN_ENV[h['name']]} to a real executable, then agentj service install"
    return _c("harness", WARN if d["decision"] == "none" else OK, harness.summary(d) + ("\n" + "\n".join(installs) if installs else ""), hint)


def check_claude_task_auth(st: State, *, read_only: bool = False) -> dict | None:
    """Ask serve for the task's real launch context, never substitute the doctor's shell."""
    cid = "claude-task-auth"
    if _fenced():
        return None
    cfg = st.agent_config() if st.exists() else None
    if not cfg or cfg.get("kind") != "claude":
        return None
    from . import claude_task_auth as auth
    result = None
    if not read_only and auth.supported():
        try:
            result = (names.ctl_call(st, {"cmd": "status", "claude_task_auth": True}, 5) or {}).get("claude_task_auth")
        except (OSError, ValueError, names.ServeBusy):
            pass
    background, main = auth.codes(result)
    hint = " / ".join(auth.ACTION) if background in auth.RENEWAL or background == "missing" else ""
    if read_only:
        hint = ("在 Agent J 主机终端运行 agentj doctor --offline，核对服务的实际后台配置。 / "
                "Run agentj doctor --offline in the Agent J host terminal to inspect the service's live background context.")
    return {**_c(cid, OK if background == "stored" else WARN,
                 auth.summary(background, main, "zh") + " / " + auth.summary(background, main, "en"), hint),
            "reason": background, "main_source": main}


def check_bound(st: State) -> dict:
    if _fenced() and not st.exists():
        return _unverifiable("bound")
    link = cloud.read_cloud(st) if st.exists() else None
    if link:
        via = "用设置码加入 / joined with a setup code" if link["via"] == "seat" else "用Agent J 主机绑定码加入 / joined with a host binding code"
        return _c("bound", OK, f"Agent J 账号 / Agent J account {link['tenant']['slug']} · {via}")
    return _c("bound", WARN, "还没加到 Agent J 账号 / not in an Agent J account yet", "agentj login")


def check_seat(st: State) -> dict:
    """P185: whether this host may serve its phones (relay seat certificate, seatcert). Never ✗: installing comes first."""
    if _fenced() and not st.exists():
        return _unverifiable("seat")
    from . import seatcert
    if not st.exists():
        return _c("seat", WARN, "还没初始化 / not initialised", "agentj setup")
    try:
        relay = st.config().get("relay") or ""
    except (OSError, ValueError):
        relay = ""
    v = seatcert.SeatCert(st, relay).view()
    if v["verdict"] in seatcert.ALLOWED:
        exp = time.strftime("%Y-%m-%d %H:%M", time.localtime(v["exp"])) if v["exp"] else "—"
        what = {"ok": f"有效，到 {exp} / valid until {exp}", "grace": "已绑定，正在确认 / bound, confirming",
                "exempt": "本机中继，不检查 / local relay, not checked",
                "unenforced": "账户服务还没启用席位证书，不检查 / the account service does not issue seat certificates yet, "
                              "not checked"}[v["verdict"]]
        return _c("seat", OK, "席位证书 / seat certificate: " + what)
    return _c("seat", WARN, "席位 / seat: " + v["verdict"], seatcert.message(v["verdict"], "zh", v["url"]) + " / "
              + seatcert.message(v["verdict"], "en", v["url"]))


def _serve_status(st: State, *, claude_api_auth: bool = False) -> dict | None:
    try:
        if _fenced() or not st.exists():
            return None
    except PermissionError:
        return None
    try:
        req = {"cmd": "status", "claude_api_auth": True} if claude_api_auth else {"cmd": "status"}
        return names.ctl_call(st, req, 5)
    except Exception:  # noqa: BLE001 — busy / not running: the row says so
        return None


def check_jev_key(svc: dict) -> dict | None:
    """P198 (I): whether the background service gets Jev's key (P157 approval layer 2, optional). Only with an installed
    service (a terminal serve sees this shell). Names only: never a value. ! when this terminal has the key and the service
    does not (one-step import); a plain ✓ "off (optional)" when neither has it."""
    if not svc.get("installed") or service.platform() not in ("linux", "macos"):
        return None
    from . import jev
    route = jev.resolve()
    if route.mode == "off":
        return _c("jev", OK, "Jev 已由主人签名关闭；本地安全闸保留 / owner-confirmed off; local gates remain")
    key = jev.ROUTES[route.mode][0] if route.mode in jev.ROUTES else service.JEV_KEY_ENV
    n = svc.get("name") or service.DEFAULT_UNIT
    has = service.env_file_has(service.env_file(n), key)
    if has:
        return _c("jev", OK, f"Jev（审批第二层）：服务有 {key} / approval layer 2: the service has {key}")
    if has is None:
        return _c("jev", WARN, "服务环境文件读不了 / the service env file cannot be read", service.MESSAGES["bad_service_env"])
    if (os.environ.get(key) or "").strip():
        return _c("jev", WARN, f"Jev 不生效：{key} 只在这个终端里，后台服务没有 / Jev is off: {key} is only in this terminal, "
                  "not in the background service", service.key_note(n, key) or "")
    return _c("jev", OK, f"Jev 尚未配置：没有 {key}；请完成安全审核选择 / Jev setup pending: no {key}; choose a review route or confirm skip")


def _bin_ids(pid: int, words: list) -> set:
    """Real paths that name the binary of process `pid` — WITHOUT running anything: the codex word of its command line and,
    when it is a codex binary itself, /proc/<pid>/exe (realpath only reads links)."""
    ids = set()
    exe = next((w for w in words[:3] if os.path.basename(w) == "codex" or os.path.basename(w).startswith("codex-")), None)
    if exe and os.path.isabs(exe):
        ids.add(os.path.realpath(exe))
    with contextlib.suppress(OSError, ValueError):
        real = os.path.realpath(os.readlink(f"/proc/{int(pid)}/exe"))
        if os.path.basename(real).startswith("codex"):
            ids.add(real)
    return ids


def codex_servers(cli_exe=None, st=None) -> dict:
    """0269 (#461): the Codex CLI Agent J runs vs. every running `codex app-server` (a shared background daemon too) — the
    customer had daemon 0.166.0 and CLI 0.160.0. Versions only; nothing is stopped or written.
    w2-sec C-1: nothing named by another process's command line is ever EXECUTED (a fenced Agent can start
    `exec -a <workdir>/codex-x … app-server`, and doctor runs unfenced after every update / in rescue ②). Only Agent J's
    own resolved CLI is asked `--version`; a server whose binary (command-line path or /proc exe, compared by real path)
    is that CLI or the binary of one of Agent J's own recorded app-servers (codex_procs.ours_alive) shows the CLI's
    version; any other shows "?" and `other: true` — a background daemon on another install is the #461 mismatch."""
    from . import codex_procs
    cli_path = cli_exe or _agent_bin("codex")
    m = re.search(r"(\d+\.\d+\.\d+)", (_version_of(cli_path) or "") if cli_path else "")
    cli = m.group(1) if m else None
    table = codex_procs.proc_table()
    ours = set()
    if st is not None:
        with contextlib.suppress(Exception):
            ours = set(codex_procs.ours_alive(st))
    mine = {os.path.realpath(cli_path)} if cli_path else set()
    rows = []
    for pid, cmd in table:
        if codex_procs.classify(cmd) != "app_server":
            continue
        ids = _bin_ids(pid, cmd.split())
        if pid in ours:
            mine |= ids
        rows.append((pid, cmd, ids))
    servers = []
    for pid, cmd, ids in rows:
        same = bool(ids & mine) or pid in ours
        servers.append({"pid": pid, "version": cli if same else None, "daemon": "daemon" in cmd.split(),
                        "ours": pid in ours, "other": bool(ids) and not same})
    mismatch = any(x["daemon"] and x["other"] for x in servers)
    return {"cli": cli, "servers": servers[:8], "mismatch": mismatch}


def check_turn(st: State, serve_status: dict | None = None) -> dict | None:
    """0269 (#461): the running turn as serve's watchdog sees it (waited, last event, tool children, stuck) + Codex versions."""
    turn = (serve_status or {}).get("turn") if isinstance(serve_status, dict) else None
    c = st.agent_config() if st.exists() else None
    codex = codex_servers(st=st) if (c or {}).get("kind") == "codex" else None
    if not isinstance(turn, dict) and not codex:
        return None
    turn = turn if isinstance(turn, dict) else {}
    parts = []
    if turn.get("busy"):
        parts.append(f"回合进行中 / turn running · {turn.get('waited_s', '?')} s · 最后事件 / last event {turn.get('idle_s', '?')} s 前 / ago"
                     f" · 子进程 / tool children {turn.get('children', '?')}" + (" · 卡住 / stuck: " + str(turn.get('why')) if turn.get("stuck") else ""))
    else:
        parts.append("没有进行中的回合 / no turn running")
    if codex:
        parts.append(f"Codex CLI {codex['cli'] or '?'} · app-server " + (", ".join(f"{x['version'] or '?'}" + (" daemon" if x["daemon"] else "") + (" other" if x.get("other") else "")
                                                                             for x in codex["servers"]) or "—"))
    bad = turn.get("stuck") or (codex or {}).get("mismatch") or turn.get("untracked")
    hint = ""
    if turn.get("untracked"):       # 0311
        parts.append("后台续做期间的消息保护未启用 / background follow-up message guard is off")
        hint = "Claude Code 没有标明每轮由谁开启；更新 Agent J / Claude Code does not name who opens a turn; update Agent J"
    if (codex or {}).get("mismatch"):
        hint = ("Codex 后台服务用的不是 Agent J 的 Codex CLI（另一份安装）：把两份更新到同一版本后运行 `agentj service restart` / "
                "the Codex background server runs another Codex install than Agent J's CLI: update both to one version")
    elif turn.get("stuck"):
        hint = "手机「设置 → 紧急修复 → 接管卡住的会话」/ phone: Settings → Emergency repair → Take over the stuck session"
    row = _c("turn", WARN if bad else OK, " · ".join(parts), hint)
    row["data"] = {"turn": turn, **({"codex": codex} if codex else {})}
    return row


def check_onboarding(st: State) -> dict:
    """F28 (P72): the seat and the two required remotes (the Agent J host's browser, the initial-pairing phone). Never ✗."""
    if _fenced() and not st.exists():
        return _unverifiable("onboard")
    if not st.exists():
        return _c("onboard", WARN, "还没初始化 / not initialised yet", "agentj init")
    try:
        from . import onboarding
        status, summary, hint = onboarding.doctor_row(st)
    except Exception as e:  # noqa: BLE001 — a doctor row, never a crash
        return _c("onboard", WARN, f"首次引导：检查失败（{_why(e)}）/ first-use setup: check failed")
    if any(d.get("source") == "account" for d in st.devices().values()):
        summary += " · 经账户页添加 / Added from account page"
    return _c("onboard", status, summary, hint)


def check_serve(st: State) -> dict:
    if _fenced():
        return _unverifiable("serve")
    if not st.exists():
        return _c("serve", WARN, "没在运行 / not running", "agentj init first")
    try:
        res = names.ctl_call(st, {"cmd": "status"}, 5)
    except names.ServeBusy:
        return _c("serve", FAIL, "在运行但不响应 / running but not answering", "systemctl --user restart agentj  (or restart `agentj serve`)")
    if clone := _clone_row(st, res):     # clone-guard 1206: said on this row too — the relay row may already be ✗
        return _c("serve", *clone)
    if res is None:
        return _c("serve", WARN, "没在运行 / not running", "agentj service install   (or `agentj serve` in a terminal)")
    if not res.get("relay_up") and res.get("relay_state", res.get("relay")) == "connecting":
        res = _wait_relay(st, res)
    up = res.get("relay_up")
    readiness = res.get("harness_readiness") or {}
    if res.get("agent") == "claude" and (res.get("agent_status") in ("down", "none", None)
            or isinstance(readiness, dict) and readiness.get("code") == "session_disconnected"):
        return {**_c("serve", WARN, "后台服务在运行，但 Claude 会话没接上 / Service running, but the Claude session is disconnected",
                     "agentj doctor --reconnect"), "session_disconnected": True}
    obs = res.get("agent_observe") if isinstance(res.get("agent_observe"), dict) else {}
    if obs.get("down") is True:
        return _c("serve", WARN, "在运行 / running · 共享会话读取连续出错，已标记断开 / shared session reads kept failing, "
                  f"marked down ({_short(str(obs.get('error') or '?'), 40)} ×{obs.get('errors', '?')})",
                  "agentj doctor --reconnect")
    if obs.get("menu") in ("rewind", "quota", "menu"):
        return _c("serve", WARN, "在运行 / running · Claude Code 菜单 / menu: " + obs["menu"],
                  "在手机菜单卡片选择操作 / Choose an action on the phone menu card")
    note = (f" · 共享会话读取重试中 / shared session read retrying ×{obs['errors']}"
            if isinstance(obs.get("errors"), int) and obs["errors"] > 0 else "")
    if not up and res.get("relay_state", res.get("relay")) == "connecting":
        return _c("serve", OK, "在运行 / running · 正在连接中继 / relay connecting" + note, "")
    from . import relaydiag
    stuck = "" if up else relaydiag.text2(res.get("relay_last"))
    return _c("serve", OK if up else WARN, "在运行 / running · relay " + ("connected" if up else "reconnecting") + note
              + (f" · {stuck}" if stuck else ""), "" if up else "agentj doctor --reconnect")


def _wait_relay(st: State, res: dict) -> dict:
    """Poll the running serve while its first relay connection is still within its start-up grace (bounded)."""
    try:
        budget = min(float(os.environ.get("AGENTJ_TEST_DOCTOR_RELAY_WAIT", DOCTOR_RELAY_WAIT)), DOCTOR_RELAY_WAIT)
    except ValueError:
        budget = DOCTOR_RELAY_WAIT
    end = time.monotonic() + budget
    try:
        if budget >= 2 and sys.stderr.isatty():
            print(f"… 服务刚启动，正在等它第一次连上中继（最多 {int(budget)} 秒）/ the service just started; waiting for its first "
                  f"relay connection (up to {int(budget)} s)", file=sys.stderr, flush=True)
    except (AttributeError, ValueError):
        pass
    while time.monotonic() < end:
        time.sleep(1)
        try:
            nxt = names.ctl_call(st, {"cmd": "status"}, 5)
        except names.ServeBusy:
            return res
        if nxt is None:
            return res
        res = nxt
        if res.get("relay_up") or res.get("relay_state", res.get("relay")) != "connecting":
            return res
    return res


TOKEN_HARNESS = ("claude", "codex", "opencode")   # each reports its own usage per turn (peer_session.py); others: 「—」


def check_friends(st: State, serve_status: dict | None = None) -> dict:
    """P71 (§17): Agent friends — switch, peer keys, seat certificate and its expiry, mailbox connected, whether this harness
    reports tokens (the friend token limits rely on it). Never ✗: friends are optional."""
    import time as _time
    from .friends import FriendStore
    from .peer import PeerKeys
    if not st.exists():
        return _c("friends", OK, "—")
    store = FriendStore(st)
    if not store.on:
        return _c("friends", OK, "关 / off (agentj friends on)")
    keys = PeerKeys.load(st)
    parts = [f"开 / on · {keys.id}" if keys else "开 / on · 还没有 ID / no ID yet"]
    fr = (serve_status or {}).get("friends") if isinstance(serve_status, dict) else None
    exp = fr.get("cert_exp") if isinstance(fr, dict) else None
    if exp is None:
        try:
            d = json.loads((st.root / "peer" / "cert.json").read_text())
            exp = d.get("exp") if isinstance(d, dict) and isinstance(d.get("exp"), int) else None
        except (OSError, ValueError):
            exp = None
    state = fr.get("state") if isinstance(fr, dict) else None
    hint, status = "", OK
    if state == "need_seat" or (not cloud.read_cloud(st) and not exp):
        parts.append("需要已付费席位 / needs a paid seat")
        hint, status = "agentj login（加入 Agent J 账号并有可用席位）/ join an account with a usable seat", WARN
    elif exp:
        left = exp - _time.time()
        parts.append(f"证书到 / certificate until {_time.strftime('%Y-%m-%d', _time.localtime(exp))}"
                     + (" (已过期 / expired)" if left <= 0 else ""))
        if left <= 0:
            status = WARN
    else:
        parts.append("证书 / certificate —")
    if state == "recovering":
        parts.append("正在恢复好友回执 / recovering friend receipts")
        status = WARN
    elif state in ("off", "start_failed") or (serve_status and fr is None):
        parts.append("好友通道未启动 / friends unavailable")
        status, hint = WARN, hint or "检查主机服务 / check agentj service status"
    elif fr is None:
        parts.append("信箱 / mailbox —（serve 没在运行 / serve not running）")
    else:
        parts.append("信箱已连上 / mailbox connected" if fr.get("mbox_up") else "信箱未连上 / mailbox not connected")
        if not fr.get("mbox_up") and status == OK and state != "off":
            status, hint = WARN, hint or "检查网络；serve 会自动重连 / check the network; serve reconnects by itself"
    c = st.agent_config()
    kind = (c or {}).get("kind")
    parts.append("tokens: " + ("harness 报 / reported by the harness" if kind in TOKEN_HARNESS else "—"))
    return _c("friends", status, " · ".join(parts), hint)


def _seen(st: State, svc: dict) -> dict:
    """P339: the service row trusts serve's own answer when the manager cannot see it (inside the Agent fence launchd's gui
    domain is invisible: `not_loaded`, never a reason to ask for sudo or a terminal)."""
    try:
        return names.seen_status(st, svc)
    except Exception:  # noqa: BLE001 — a doctor row, never a crash
        return svc


def _svc(why: str, status: str, summary: str, hint: str = "") -> dict:
    """R-0045: a non-ok `service` row also says why in a closed word (upgrade_diag.SERVICE_REASONS) the report may carry."""
    from .upgrade_diag import service_reason
    row = _c("service", status, summary, hint)
    if service_reason(why):
        row["service_reason"] = why
    return row


def _not_active(svc: dict) -> str:
    from .upgrade_diag import SERVICE_STATES
    state = svc.get("active")
    return "not_active:" + (state if state in SERVICE_STATES else "unknown")


def check_service(svc: dict, legacy: dict | None = None) -> dict:
    legacy = legacy or {}
    if legacy.get("installed") and not svc.get("installed"):
        return _svc("legacy_name", WARN, f"还是旧名字的服务 {legacy.get('name')}（{legacy.get('active')}）/ the service still has its old "
                  f"name {legacy.get('name')}", "运行 agentj service install 换成新名字 / run `agentj service install` to switch to "
                  "the new name")
    if svc.get("kind") == "none":
        why = service.classify_no_manager() if svc.get("active") == "no_systemctl" else None
        return _svc("no_manager", WARN, f"没有可用的服务管理器 / no service manager ({svc.get('active')})",
                  service.MESSAGES[why] if why in service.NO_MANAGER else "run `agentj serve` under tmux / your own supervisor")
    if svc.get("kind") == "systemd" and svc.get("active") not in ("active", "inactive", "failed", "activating", "deactivating"):
        why = service.systemd_problem()
        if why in service.NO_MANAGER:
            return _svc("no_manager", WARN, f"没有可用的 systemd / no usable systemd ({why})", service.MESSAGES[why])
    n = svc.get("name")
    if not svc.get("installed"):
        return _svc("not_installed", WARN, "没安装 / not installed", "agentj service start")
    try:
        mismatch = service.binary_env_mismatches(n)
    except (OSError, service.ServiceError):
        return _svc("inspect_failed", FAIL, "Cannot inspect harness path settings", "Check service env path assignments; never dump credentials")
    if mismatch:
        return _svc("env_mismatch", FAIL, "unit/env file harness paths disagree: " + ", ".join(mismatch),
                  "Run `agentj service install` to remove stale unit paths; saved env overrides are preserved")
    missing = service.path_missing_harnesses(svc)
    if missing:
        return _svc("path_missing", WARN, "服务 PATH 找不到已安装的 Agent / Installed harness missing from service PATH: " + ", ".join(missing),
                  "agentj service install")
    if svc.get("active") == "active" and svc.get("seen_by") == "socket":
        return _c("service", OK, f"{n} 在运行（serve 在应答；这里看不到 launchd / systemd）/ running (serve answers; the service "
                  "manager is not visible from here)")
    if svc.get("active") == "active":
        return _c("service", OK, f"{n} 已安装、运行中 / installed, active")
    hint = (f"journalctl --user -u {n} -n 50" if svc.get("kind") == "systemd" else "cat <state dir>/service.log")
    hint = "agentj service start; " + hint
    return _svc(_not_active(svc), FAIL, f"{n} 已安装但没在运行 / installed but {svc.get('active')}", hint)


def check_alias() -> dict:
    """The extra command names (alias.py), one row, never a failure: `aj`, and on a migrated computer the old `jarvis`."""
    from . import alias
    try:
        rows = alias.status_all()
    except OSError:
        return _c("alias", OK, "—")
    parts, warn = [], False
    for r in rows:
        n = r["name"]
        if n == alias.COMPAT:
            warn = warn or r["state"] == "absent"
            parts.append("旧版命令兼容 / legacy command compatibility: " + r["state"] + " (agentj.app/docs/legacy-migration/)")
            continue
        if r["state"] == "installed":
            parts.append(f"{n} → agentj ({tilde(r['link'])})" + (" · 下个版本移除 / goes away next version" if n == alias.COMPAT else ""))
        elif r["state"] == "taken":
            parts.append(f"`{n}` 已被 {tilde(r['link'])} 占用，用 agentj / `{n}` is taken: use agentj")
        elif r["state"] == "absent":
            warn = True
            parts.append(f"没有 {n} / no `{n}`")
        else:
            parts.append(f"不装 {n} / no `{n}` (" + {"checkout": "source checkout",
                                                       "no_agentj": "agentj not on PATH"}.get(r["state"], r["state"]) + ")")
    return _c("alias", WARN if warn else OK, " · ".join(parts), "agentj alias install" if warn else "")


def check_migration(st: State) -> dict | None:
    """Only while the 0.9 state directory could not be moved yet (a serve is running on it)."""
    from . import migrate
    if migrate.pending() == "serve_running":
        return _c("migrate", WARN, f"状态目录还在旧路径 / still at the old path ({tilde(str(st.root))})",
                  "停掉旧的 serve：agentj service install（会换掉旧服务），之后自动搬 / stop the old serve (agentj service install)")
    return None


def check_plaza(st: State) -> dict | None:
    """#466/#478: only while a plaza package's self-check waits for dependencies — which ones, and the PATH it searched."""
    try:
        from . import market
        recs = [r for r in market.read_installed(st) if (r.get("verify") or {}).get("state") == "pending"]
    except Exception:  # noqa: BLE001 — a doctor row, never a crash
        return None
    if not recs:
        return None
    what = "；".join(f"{r['name']}: {', '.join(map(str, r['verify'].get('missing') or ['?']))}" for r in recs[:6])
    return _c("plaza", WARN, f"广场包依赖待补 / plaza dependencies pending — {what}",
              f"自检 PATH / self-check PATH {market.VERIFY_PATH}（不含用户目录 / no user folders）；补齐后 / then: agentj plaza verify <name>")


def check_install_dir() -> dict | None:
    """Agent J-owned state, cache, service and harness files with a foreign owner.
    Read-only scan outside the fence; repair still requires the paired administrator card.
    """
    if _fenced() or update.market_managed():
        return None
    from .upgrade_owner import blocked
    own = blocked()
    if not own:
        return None
    who = "root" if own["owner_kind"] == "root" else "另一个账号 / another account"
    return _c("install-dir", WARN, f"Agent J 自有路径属于 {who}，这个账号无法写入 / Agent J-owned path belongs to {who}: "
              "this account cannot write it", own["fix"] + "  （手机弹一张管理员密码卡 / one administrator card on the phone）")


def check_linger(svc: dict, environ=None) -> dict | None:
    """Linux + systemd: is the user manager kept after logout (`loginctl enable-linger`)? Needed on a server, where nobody
    stays logged in; on a desktop session it is fine either way. None = not applicable."""
    if svc.get("kind") != "systemd":
        return None
    e = os.environ if environ is None else environ
    lg = service._linger()
    if lg == "yes":
        return _c("linger", OK, "已开 / on (serve keeps running after logout)")
    if lg is None:
        return None
    return _c("linger", WARN, "关：退出登录或重启后本席位可能离线 / off: logout or reboot can leave this seat offline",
              "loginctl enable-linger $USER; 需要管理员时用 agentj sudo 手机密码卡 / use agentj sudo with the paired phone password card if root is required")


def check_login_session(svc):
    if svc.get("kind") != "launchd":
        return None
    try:
        available = service._launchctl("print", service._gui(), timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        available = False
    return _c("login-session", OK if available else WARN,
              "图形登录会话可用 / GUI login session available" if available else "本用户尚未登录图形界面，LaunchAgent 不会运行 / no GUI login for this user; LaunchAgent cannot run",
              service.login_reminder())


def check_service_environment(svc: dict, environ=None, runtime=None) -> dict | None:
    """P495: the running service's own fixed presence projection; no kernel env reads."""
    if svc.get("kind") not in ("systemd", "launchd"):
        return None
    from . import service_runtime
    shell = os.environ if environ is None else environ
    live = runtime.get("environment") if isinstance(runtime, dict) else None
    hint = ("服务不读取终端启动文件；在设置配置模型代理，安装 CLI 后重新安装服务。"
            "大陆网络可用 agentj provider ark 或 agentj provider bailian，再在手机确认密钥。 / "
            "Services do not read shell startup files. Configure the model proxy in Settings; reinstall the service "
            "after installing a CLI. For mainland networks use agentj provider ark or agentj provider bailian, "
            "then confirm the key on the phone.")
    if not service_runtime.valid(live):
        return _c("service-environment", WARN, "AJ_ENV_UNAVAILABLE: 服务未报告运行时环境存在性 / service runtime presence unavailable", hint)
    rows = [{"name": k, "terminal": bool(shell.get(k)), "service": live[k]} for k in service_runtime.NAMES]
    different = any(r["terminal"] != r["service"] for r in rows)
    return _c("service-environment", WARN if different or not live["PATH"] or not live["HOME"] else OK,
              "AJ_ENV_PRESENCE_" + ("DIFFERENT" if different else "MATCH") + ": " + json.dumps(rows, ensure_ascii=True) +
              "；仅存在性，相同不证明路径或代理设置相同 / presence only; paths and proxy settings may still differ", hint)


def check_launchd_environment(svc: dict, environ=None) -> dict | None:
    """Compare configured service context with this terminal; names/booleans only, never values."""
    if svc.get("kind") != "launchd":
        return None
    shell = os.environ if environ is None else environ
    hint = ("在手机设置中配置模型代理；安装 CLI 后运行 agentj service install，再运行 agentj doctor --offline。"
            "launchd 不读取终端的 shell 启动文件。/ Configure the model proxy in phone Settings; after installing a CLI, "
            "run agentj service install, then agentj doctor --offline. launchd does not read shell startup files.")
    values = service.launchd_environment(svc["path"]) if svc.get("path") else None
    if values is None:
        return _c("launchd-environment", WARN, "无法读取后台环境 / background environment unavailable", hint)
    names = ("PATH", "HOME", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "all_proxy", "no_proxy")
    # launchd defaults HOME to the account home; its manager may supply additional values we cannot infer here.
    configured = {**values}
    import pwd
    configured.setdefault("HOME", pwd.getpwuid(os.getuid()).pw_dir)
    different = [k for k in names if (shell.get(k) or "") != (configured.get(k) or "")]
    return _c("launchd-environment", WARN if different else OK,
              "终端与服务配置不同的变量名 / terminal vs configured service differences: " + (", ".join(different) or "none") +
              "；不含变量值，运行时继承环境未核实 / values hidden; inherited runtime environment unverified", hint)


def check_claude_api_auth(st, svc, runtime=None, environ=None):
    """Names and sources only. A shell assignment does not prove that serve inherited it."""
    if _fenced():
        return None
    cfg = st.agent_config() if st.exists() else None
    if not cfg or cfg.get("kind") != "claude":
        return None
    from . import claude_auth, service_runtime

    shell = os.environ if environ is None else environ
    live = runtime.get("claude_api_env") if isinstance(runtime, dict) else None
    sources = {"terminal / 终端": service_runtime.claude_api_env(shell)}
    if isinstance(live, list):
        sources["running Agent J service / 运行中的服务"] = [k for k in service_runtime.CLAUDE_API_NAMES if k in live]
    if svc.get("installed"):
        path = service.env_file(svc["name"], shell)
        sources["service env file / 服务环境文件"] = [k for k in service_runtime.CLAUDE_API_NAMES if service.env_file_has(path, k)]
        if svc.get("kind") == "launchd" and svc.get("path"):
            sources["launchd plist / 启动配置"] = service.launchd_api_names(svc["path"])
    settings = runtime.get("claude_api_settings") if isinstance(runtime, dict) else None
    if isinstance(settings, dict):
        for source in claude_auth.API_SETTINGS_SOURCES:
            entry = settings.get(source)
            if isinstance(entry, list):
                sources["service " + source] = [k for k in (*service_runtime.CLAUDE_API_NAMES, "apiKeyHelper") if k in entry]
    for source, variables in claude_auth.api_settings(shell, cfg.get("dir")).items():
        if variables != sources.get("service " + source):
            sources[source] = variables
    found = [f'{source} ({", ".join(variables)})' for source, variables in sources.items() if variables]
    if not found:
        return None
    return _c("claude-api-auth", WARN, "Claude Code API credentials found / 发现 Claude Code API 凭据 · " + " · ".join(found),
              "要用订阅，请在所列来源停用 API 凭据，在 Claude Code 用订阅账号登录，重启 Agent J 服务或共享会话。"
              "只看变量名，请勿发送凭据值。 / To use your subscription, disable the listed API credentials at their source, "
              "sign in to Claude Code with your subscription, and restart the Agent J service or shared session. Never share credential values.")


def check_shared_controls(st: State, offline: bool = False) -> dict | None:
    c = st.agent_config() if st.exists() else None
    if not c or c.get("kind") != "claude" or c.get("session_mode", "independent") != "shared":
        return None
    from . import shared, shared_interrupt
    rows = shared.claude_sessions(c["dir"])
    pin = c.get("shared_session_id")
    rows = [r for r in rows if r.get("sessionId") == pin] if pin else rows
    from . import owner_tool, shared_controls
    binary = shared_interrupt.herdr_bin(not offline)
    why = None if _fenced() else owner_tool.find("herdr", serve=True, ask=not offline)[1]      # this terminal finds what the service may not
    if why and binary:
        zh, en = shared_controls.WHY["herdr_" + why if why != "missing" else "no_herdr"]
        return _c("shared-controls", WARN, "Agent J 服务用不了 Herdr / the Agent J service cannot use Herdr",
                  zh.format(name="model") + " / " + en.format(name="model"))
    pane = shared_interrupt.locate(rows[0], binary)[0] if binary and len(rows) == 1 else None
    return _c("shared-controls", OK if pane else WARN,
              "桌面对话可精确定位 / exact desktop conversation found" if pane else
              "未找到外部桌面终端的 Herdr 通道；Agent J 自启会话另有内置通道 / no external Herdr route; Agent J-owned sessions use their built-in route",
              "在当前 Claude Code 终端运行 /compact 或按 Esc；手机设置 → 会话模式 → 独立会话，由 Agent J 管理新会话。"
              "/ Run /compact or press Esc in that Claude Code terminal; Settings → Session mode → Use a separate session for an Agent J-managed session.")


def check_estop(st: State) -> dict:
    """The stop switch (ADR-A51): on = the Agent and the scheduled tasks do nothing until a human resumes."""
    if _fenced() and not st.exists():
        return _unverifiable("estop")
    from . import controls
    if not st.exists():
        return _c("estop", OK, "未急停 / not stopped")
    e = controls.estop_state(st)
    if e["on"]:
        by = e.get("by") or "?"
        if by.startswith("phone:"):
            by = "手机 / phone " + (st.devices().get(by[6:], {}).get("name") or by[6:])
        return _c("estop", WARN, f"⛔ 已急停 / STOPPED ({by})",
                  "确认没事了再恢复 / resume when it is safe: agentj resume   (或手机上「恢复」/ or 恢复 on the phone)")
    return _c("estop", OK, "未急停 / not stopped")


def check_tasks(st: State) -> dict:
    if _fenced() and not st.exists():
        return _unverifiable("tasks")
    from . import tasks
    c = st.agent_config() if st.exists() else None
    rows = tasks.rows(st, c["dir"]) if c else []
    if not rows:
        return _c("tasks", OK, "没有定时任务 / no scheduled tasks")
    bad = [r for r in rows if r["problems"]]
    on = sum(1 for r in rows if r["enabled"])
    stale = [r for r in rows if r["stale"]]
    s = f"{len(rows)} 个任务，{on} 个已启用 / {len(rows)} tasks, {on} enabled"
    if bad or stale:
        what = (f"{bad[0]['id']}: {bad[0]['problems'][0]}" if bad else f"{stale[0]['id']} 改动后需重新启用 / changed, enable again")
        failures = [p for r in bad for p in r["problems"] if p.startswith(tasks.READ_FAILED)]
        details = " · ".join(failures) if failures else what[:120]
        return _c("tasks", WARN, s + f" · {len(bad)} 无效 / invalid, {len(stale)} 待重新启用 / changed — " + details,
                  "agentj tasks list")
    return _c("tasks", OK, s)


def check_notify_schedules(st: State) -> dict | None:
    from . import notify, notify_schedule, preferences, privacy, systasks
    try:
        registered = {row["id"] for row in notify.rows(preferences.effective(st))}
    except (OSError, preferences.ConfigError):
        return None
    found = set()

    def collect(source, reference, command):
        # Output identifiers only. Raw commands, option values and environment stay private.
        if not re.fullmatch(r"[A-Za-z0-9_./:@-]{1,120}", reference) or privacy.redact(reference, paths=True) != reference:
            reference = ""
        found.update((name, source, reference) for name in notify_schedule.names(command) if name not in registered)

    systasks.scan_snapshot(run=notify_schedule.run, inspect=collect)
    if not found:
        return None
    entries = [f"{name} ({source} {ref})" if ref else f"{name} ({source})" for name, source, ref in sorted(found)[:8]]
    if len(found) > len(entries):
        entries.append(f"+{len(found) - len(entries)}")
    return _c("notify-schedules", WARN, "定时任务使用未登记的通知来源 / Scheduled jobs use unregistered notify sources: "
              + ", ".join(entries), "在设置中核对自动化通知 / Review automation notifications in Settings: agentj notify --list")


def check_activity(st: State) -> dict:
    from . import activity
    if not st.exists():
        return _c("activity", OK, "—")
    on = activity.enabled(st)
    return _c("activity", OK, ("开 / on" if on else "关 / off") + f" · 本机 {activity.size(st) // 1024} KiB，保留 30 天 / kept 30 days"
              + " (agentj config activity on|off)")


def check_update(offline: bool = False) -> dict:
    if offline:
        return _c("update", WARN, "跳过 / skipped (--offline)")
    r = update.check(timeout=NET_TIMEOUT)
    if r["status"] == "newer":
        from .rescue_kit import releases_behind
        n = releases_behind(r["current"], r["latest"])
        return _c("update", WARN, f"有新版本 / newer version {r['latest']} (installed {r['current']})" + (f"，落后 {n} 个版本 / {n} releases behind" if n >= 2 else ""),
                  "手机发 /update，或运行 / send /update from the phone, or run: agentj update apply" if n >= 2 else "Agent 自己升级 / the Agent runs: agentj update apply")
    if r["status"] == "current":
        return _c("update", OK, f"已是最新 / up to date ({r['current']})")
    if r["status"] == "ahead":
        return _c("update", OK, f"比公开仓库最新的发布版还新，不用管 / ahead of the newest public release, nothing to do ({r['current']} > {r['latest']})")
    if r["why"] == "off":
        return _c("update", WARN, "不检查 / check disabled (AGENTJ_UPDATE_URL=off)")
    return _c("update", WARN, f"查不到最新版本 / could not check ({r['why']})",
              "不是错误：多半是没网或 GitHub 连不上，不影响使用 / not an error: offline or GitHub unreachable; agentj still works")


def check_wechat(st):
    res = _serve_status(st) or {}
    wc = res.get("wechat") or {}
    if not isinstance(wc, dict) or not wc.get("error"):
        return None
    from .wechat import error_hint
    code = wc["error"]
    return _c("wechat", WARN, "微信收消息异常 / WeChat receiving error: " + str(code),
              error_hint(code, "zh") + " / " + error_hint(code, "en"))


def check_mail_owner(st):
    """#0302 security r5 M1: owner mail counts as the owner only with a pinned trusted mail server (auth_servid)."""
    from . import mail
    try:
        cfg = mail.read_config(st)
    except Exception:  # noqa: BLE001 — no / unreadable mail config: nothing to say here
        return None
    try:
        auto = bool(cfg.get("auth_servid")) and mail.servid_status(cfg, mail.read_state(st))["source"] == "auto"
    except Exception:  # noqa: BLE001 — no readable mail state: no info line
        auto = False
    if auto:
        return _c("mail-owner", OK, mail.SERVID_AUTOPIN_ZH.format(servid=cfg["auth_servid"]) + " / "
                  + mail.SERVID_AUTOPIN_EN.format(servid=cfg["auth_servid"]))
    if not cfg.get("enabled") or cfg.get("auth_servid") or not any(
            isinstance(r, dict) and r.get("role") == "owner" for r in cfg.get("allow") or []):
        return None
    hint = mail.servid_hint(cfg)          # 0304 A4: known providers pin themselves; Outlook / custom servers do not
    if hint == "unpinned_outlook":
        how = ("Outlook 的校验结果不写服务器名，暂时不能自动或手动固定，主人邮件会一直按普通来信处理 / Outlook's check results "
               "carry no server name, so it cannot be pinned (automatically or by hand) yet; owner mail stays ordinary mail")
    else:
        how = (("Gmail 会自动固定，这里的固定被清空了；" if hint == "unpinned_known" else "自建或其他邮箱需要手动固定；")
               + "设置→邮件：先「测试连接」，再点「只认这台服务器写的校验结果」 / "
               + ("Gmail pins itself; this pin was cleared. " if hint == "unpinned_known" else "Custom and other providers are pinned by hand. ")
               + "Settings → Mail: run the connection test, then tap \"Trust only this server's check results\"")
    return _c("mail-owner", WARN,
              "主人邮件暂按普通来信处理：还没固定校验服务器 / owner mail is treated as ordinary mail until its check server is pinned",
              how)


def check_local_files(st):
    from . import local_files
    if sys.platform != "darwin":
        return None
    tcc = local_files.snapshot(st).get("tcc") or {}
    rows = tcc.get("folders") or {}
    ready = all(rows.get(k) == "readable" for k in ("Downloads", "Desktop", "Documents")) and tcc.get("automation") == "available"
    return _c("local-files", WARN, "上次主机权限检查可读；系统设置可能已变化 / last host check readable; settings may have changed" if ready else
              "下次在 Agent J 主机前时点一下文件夹和 Finder 自动化权限；手机授权不会改变 macOS 权限 / next time at the computer, allow folders and Finder Automation",
              "agentj files prepare --at-computer (owner terminal; optional Full Disk Access)")


def check_heartbeat_pickup(st):
    from .heartbeat import _read_regular, STATE_FILE
    from .heartbeat_todo import MISSED_LIMIT
    try:
        data = json.loads(_read_regular(st.root / STATE_FILE, 256 * 1024) or '{}')
        count = data.get('todo_misses', 0) if isinstance(data, dict) else 0
    except (ValueError, OSError):
        count = 0
    if type(count) is int and count >= MISSED_LIMIT:
        return _c("heartbeat-todo", WARN, f"连续 {count} 次空闲心跳有待办未开工 / {count} idle beats missed ready work",
                  "agentj card todo due --json")


def check_heartbeat_prompt():
    from .heartbeat import prompt_view
    from .preferences import get, read, ConfigError
    try:
        language = get(read()[1], "appearance.language", "zh")
    except (OSError, ConfigError):
        return _c("heartbeat-template", WARN, "无法读取心跳配置 / Heartbeat configuration unavailable")
    view = prompt_view("en" if language == "en" else "zh")
    return _c("heartbeat-template", WARN if view["update_available"] else OK,
              "出厂清单有更新，可一键合并 / Factory checklist updated; merge in one tap" if view["update_available"] else
              "心跳巡检清单已更新 / Heartbeat checklist current",
              "设置 → 心跳 → 合并出厂清单 / Settings → Heartbeat → Merge factory checklist")


def run(st: State | None = None, offline: bool = False, diag: bool = False) -> list[dict]:
    st = st or State()
    try:
        svc = service.status()
    except PermissionError:
        svc = {"installed": False, "kind": "unknown"}
    out = [check_version(st), check_python(), check_websockets(), check_platform(), check_state(st), check_keep_awake(), check_browser(st)]
    if offline:
        out += [_c("relay", WARN, "跳过 / skipped (--offline)"), _c("dashboard", WARN, "跳过 / skipped (--offline)")]
    else:
        out += [check_relay(st), check_dashboard(st)]
    mig = check_migration(st)
    if mig:
        out.append(mig)
    out += list(filter(None, [check_local_files(st), check_wechat(st), check_mail_owner(st), check_install_dir()]))
    out += [check_agent(st), check_heartbeat_prompt()]
    if not diag and not _fenced() and (row := check_opencode(st)):
        out.append(row)
    out += list(filter(None, [check_heartbeat_pickup(st)]))
    setup_row = check_harness_setup(st)
    if setup_row:
        out.append(setup_row)
    mode_row = check_session_mode(st)
    if mode_row:
        out.append(mode_row)
    inbound_row = check_shared_inbound(st, read_only=diag)
    if inbound_row:
        out.append(inbound_row)
    statusline_row = check_shared_statusline(st)
    if statusline_row:
        out.append(statusline_row)
    hooks_row = check_shared_hooks(st, read_only=diag)
    if hooks_row:
        out.append(hooks_row)
    shared_row = check_codex_shared(st)
    if shared_row:
        out.append(shared_row)
    daemon_row = check_codex_daemon(st, svc)
    if daemon_row:
        out.append(daemon_row)
    perm_row = check_codex_perm(st)
    if perm_row:
        out.append(perm_row)
    reach_row = check_chatgpt(st, offline)
    if reach_row:
        out.append(reach_row)
    out += [check_agent_cli(st, svc), check_harness(svc), *filter(None, [check_claude_task_auth(st, read_only=diag)]),
            check_fence(st), check_danger(st), check_passphrase(st), check_bound(st), check_seat(st), *filter(None, [check_jev_key(svc)]), check_onboarding(st),
            check_serve(st), check_friends(st, _serve_status(st)), *filter(None, [check_turn(st, _serve_status(st))]), check_service(_seen(st, svc), service.legacy_status()), check_resources(svc), check_alias(),
            check_estop(st), check_tasks(st), check_activity(st), *filter(None, [check_plaza(st)])]
    out += check_asr(st)
    out += check_preferences(st)
    out += check_main_identity(st)
    out.append(check_skills())
    out.append(check_local_patches())
    out += [check_google(st), check_first_run(st)]
    runtime = _serve_status(st, claude_api_auth=True)
    out += list(filter(None, [check_launchd_environment(svc), check_service_environment(svc, runtime=runtime),
                              check_claude_api_auth(st, svc, runtime), check_shared_controls(st, offline)]))
    login = check_login_session(svc)
    if login:
        out.append(login)
    lg = check_linger(svc)
    if lg:
        out.append(lg)
    recovery = check_upgrade_restart(st, svc)
    if recovery:
        out.append(recovery)
    from . import auto_update
    ar = auto_update.read(st).get("result")
    out.append(_c("auto-update", OK, ("on" if auto_update.enabled(st) else "off") + " · 03:00–05:00 local" +
                  (" · " + auto_update.notice(ar) if ar else " · no previous result")))
    out.append(check_update(offline))
    return out


def check_chatgpt(st: State, offline: bool = False) -> dict | None:
    """P175: the Agent is Codex (or none is chosen yet and Codex is installed) → can the Agent J host reach OpenAI through the
    proxy the service uses? Warn at most; a mainland-China install is pointed at OpenCode + a local model before the first
    turn fails, not after."""
    c = st.agent_config() if st.exists() else None
    if c and c.get("kind") != "codex":
        return None
    if not c and not _agent_bin("codex"):
        return None
    if offline:
        return None                       # a network check only: --offline leaves no row
    from . import chatgpt_reach, preferences
    from .proxy import environment
    try:
        env = environment(os.environ, preferences.effective(st))
    except Exception:  # noqa: BLE001
        env = dict(os.environ)
    row = chatgpt_reach.doctor_row(env)
    if row is None:
        return None
    status, summary, hint = row
    return _c("chatgpt", OK if status == "ok" else WARN, summary, hint)


def check_google(st: State) -> dict:
    """P115 / P91: the pinned Google CLI (optional: warn at most, never ✗)."""
    try:
        from . import google
        status, summary, hint = google.doctor_row(st)
    except Exception as e:  # noqa: BLE001
        return _c("google", WARN, f"Google 工具：检查失败（{_why(e)}）/ Google tools: check failed")
    return _c("google", status, summary, hint)


def check_first_run(st: State) -> dict:
    """P115 / P92: the first-run checklist (never ✗: not starting it is the owner's choice)."""
    try:
        from . import first_run
        status, summary, hint = first_run.doctor_row(st)
    except Exception as e:  # noqa: BLE001
        return _c("first-run", WARN, f"首次准备：检查失败（{_why(e)}）/ first-run checklist: check failed")
    return _c("first-run", status, summary, hint)


def check_asr(st: State) -> list[dict]:
    """Local transcription (PROTOCOL §10.9): the rows come from asr.py (its engine, model, worker). A failure there is a row,
    never a crash of the doctor."""
    try:
        from . import asr
        from . import preferences
        cfg=preferences.effective(st)
        if preferences.get(cfg,'voice.asr.mode')=='custom':
            return [_c('asr', OK, '自定义语音转写已配置；本地模型按需回退 / custom ASR configured; local model only on fallback',
                       'agentj asr test --json')]
        rows = asr.doctor_rows(st.root,engine_override=preferences.get(cfg,"voice.asr.engine"))
    except Exception as e:  # noqa: BLE001
        return [_c("asr", WARN, f"本地语音转写：检查失败（{_why(e)}）/ local transcription: check failed")]
    out = []
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict) and isinstance(r.get("id"), str) and r.get("status") in MARK and isinstance(r.get("summary"), str):
            out.append(_c(r["id"][:10], r["status"], r["summary"][:200], str(r.get("hint") or "")[:300]))
    return out


def check_upgrade_restart(st, svc):
    from . import service_recovery
    result = service_recovery.health(st, svc)
    return _c('upgrade-restart', *result, 'agentj service start; agentj doctor') if result else None


def run_upgrade(st=None):
    """Package/service integrity + read-only patch inventory; no workflow, ASR, billing or network probes."""
    from . import main_identity
    st = st or State()
    svc = service.status()
    rows = [check_version(st), check_python(), check_websockets(), check_platform(), check_state(st),
            check_serve(st), check_service(_seen(st, svc), service.legacy_status())]
    from . import preferences
    try:
        version = main_identity.verify_core()['version']
    except main_identity.IdentityError:
        version = None
        rows.append(_c('main-core', FAIL, 'Packaged identity integrity failed', 'Reinstall the verified wheel'))
    if version is not None:
        rows.append(_c('main-core', OK, f'Packaged main-Agent core v{version}: verified'))
        try:
            try:
                cfg = st.agent_config() if st.exists() else None
            except (PermissionError, preferences.ConfigError, UnicodeDecodeError) as e:
                # 0387: the owner's settings file is owner data — the nightly path used to call it "Packaged identity
                # integrity failed" (main-core) and roll the upgrade back for a file the previous version read the same way.
                if isinstance(e, PermissionError) and _fenced():
                    raise
                rows.append(_config_row('main-config', 'settings_unreadable' if isinstance(e, PermissionError) else 'settings_invalid',
                                        WARN, 'agentj config validate --json'))
                cfg = None
            audit = _launch_audit(st, cfg) if cfg else None
            if audit:
                ok, reason = audit
                expected_refresh = reason == 'restart main Agent: identity metadata differs' or reason.startswith('no verified main Agent launch')
                rows.append(_c('main-inject', OK if ok else WARN if expected_refresh else FAIL,
                               reason, 'Send a phone message; if shared Claude needs a new session, tell the owner; never force /clear'))
        except PermissionError as e:
            rows.append(_denied('main-inject', e))
        except (OSError, ValueError):   # incl. IdentityError: the package is verified, this config's identity is not buildable
            rows.append(_config_row('main-config', 'identity_unbuildable', FAIL, 'Reinstall the verified wheel'))
    recovery = check_upgrade_restart(st, svc)
    if recovery:
        rows.append(recovery)
    rows.append(check_local_patches())
    return rows


def run_read_only(st=None):
    """Closed inspection-only path: no active probes, migration, repair or service RPC.

    Full doctor retains its repair contract. Report findings and repair hints here;
    never run a harness, fence probe or updater as a side effect of inspection.
    """
    st = st or State()
    rows = [check_version(st), check_python(), check_platform(), check_state(st), check_heartbeat_prompt()]
    rows += list(filter(None, [check_heartbeat_pickup(st)]))
    rows += list(filter(None, [check_session_mode(st), check_shared_inbound(st, read_only=True),
                              check_shared_hooks(st, read_only=True), check_shared_statusline(st), check_install_dir(),
                              check_claude_api_auth(st, {})]))
    task_auth = check_claude_task_auth(st, read_only=True)
    if task_auth:
        rows.append(task_auth)
    rows += check_main_identity(st)
    rows.append(check_skills())
    rows.append(check_local_patches())
    rows.append(_c("read-only", OK, "只读检查；未运行安装、修复、重连或主动探测 / Read-only: installation, repair, reconnect and active probes skipped",
                   "agentj doctor"))
    return rows


def _host_rows():
    """0.31.13 V4: in the Default Agent's fence (scratch XDG, hidden state) the host's own rows — what its main harness sees,
    local relay and state — over the elevate `health` op with `diag` (review: read-only on the host; only a serve of this very
    version is asked — an older one would run its full doctor); None → the fenced rows."""
    if os.environ.get("AGENTJ_DEFAULT_AGENT") != "1" or not _fenced():
        return None
    h = update.host_channel(st := State()) and update._host(st, "health", update.HEALTH_TIMEOUT + 30, diag=True) or {}
    rows = [r for r in h.get("checks") or () if isinstance(r, dict) and r.get("status") in MARK and isinstance(r.get("summary"), str)]
    return [{"id": "", "hint": "", **r} for r in rows] or None


def diag():
    """Serve's `health` op with `diag` (the Default Agent's doctor): read-only — no upgrade repair or hand-off, shared hooks /
    inbound / task auth inspected only — and nothing identifying (it reaches a third-party model): no account slug or peer
    id, URLs as scheme://host[:port], host / user names and homes redacted."""
    from .default_agent import origin
    from .upgrade_diag import redact
    rows = run(diag=True)
    for r in rows:
        if r["id"] == "bound" and r["status"] == OK or r["id"] == "friends" and r["summary"].startswith("开"):
            r["summary"] = "已绑定 / bound" if r["id"] == "bound" else "已开 / on"
        for k in ("summary", "hint"):
            r[k] = redact(re.sub(r"(?i)[a-z][a-z0-9+.-]*://[^\s)]+", lambda m: origin(m[0]) or "<url>", r.get(k) or ""))
    print(json.dumps({"checks": rows}, ensure_ascii=False))


def main(as_json: bool = False, offline: bool = False, isolation_only: bool = False, upgrade_only: bool = False, post_upgrade: bool = False, read_only: bool = False) -> int:
    host = None if read_only or isolation_only or upgrade_only or offline else _host_rows()
    checks = host or (run_read_only() if read_only else [isolation_preflight()] if isolation_only else run_upgrade() if upgrade_only else run(offline=offline))
    # Also handles old apply versions that only know plain `doctor --json`.
    st = State()
    upgrade_context = not read_only and not offline and not isolation_only and not _fenced() and (post_upgrade or update.upgrade_due(st))
    if upgrade_context:
        # Keep the repair input and receipt on the caller's diagnostic scope.
        if ids := update.repair_upgrade(st, checks):
            checks = run_upgrade(st) if upgrade_only else run(offline=False)
        if "upgrade-handoff" in ids:    # #460: read by service_recovery.via_host through the host's `health` op
            checks.append(_c("upgrade-handoff", OK, "升级后的服务重启已安排 / the upgraded service's restart is scheduled"))
    if not (read_only or isolation_only or upgrade_only or upgrade_context or host):
        if finding := check_notify_schedules(st):
            checks.append(finding)
    failed = bool(update.upgrade_blockers(checks)[0]) if upgrade_context else any(c["status"] == FAIL for c in checks)
    if as_json:
        print(json.dumps({"tool": DIST, "version": __version__, "ok": not failed, "checks": checks}, ensure_ascii=False, indent=1))
    else:
        for c in checks:
            print(f"{MARK[c['status']]} {c['id']:<10} {c['summary']}" + (f"\n    → {c['hint']}" if c["hint"] and c["status"] != OK else ""))
        print(("✗ 有问题要修 / something to fix" if failed else "✓ 没有阻塞问题 / nothing blocking") + f"  ({DIST} {__version__})")
    return 1 if failed else 0


def check_preferences(st):
    from . import preferences, voice
    rows=[]
    try:
        cfg=preferences.effective(st)
        from .config_migrations import run
        pending=run(st,pending=True)['pending']
        if pending and st.exists():
            rows.append(_c("voice-migration",WARN,"configuration migrations pending; applied automatically at next serve start",
                           "agentj config migrate; agentj doctor --offline --json"))
        _,overrides=preferences.read()
        provider=preferences.get(cfg,'voice.tts.provider')
        model=preferences.get(overrides,'voice.tts.model')
        factory=preferences.SCHEMA['voice.tts.model'].get('providerDefaults',{}).get(provider,preferences.SCHEMA['voice.tts.model']['default']) if provider in ('openai','elevenlabs') else None
        if factory and model and model!=factory:
            old=model in ('gpt-4o-mini-tts','tts-1','tts-1-hd','gpt-4o-mini-tts-2025-03-20','gpt-4o-mini-tts-2025-12-15') and provider=='openai'
            rows.append(_c("voice-model",WARN,
                           "selected speech model retained; OpenAI shutdown 2027-01-06" if old else "custom speech model retained; check provider availability",
                           "agentj config set voice.tts.model "+factory))
        telegram_enrolled = None
        if any(x.get("type") == "telegram" for x in preferences.get(cfg, "channels.items", [])):
            from . import telegram
            if telegram.enrollment(st):
                live = _serve_status(st)
                if isinstance(live, dict) and live.get("ok") is True and isinstance(live.get("telegram"), dict):
                    telegram_enrolled = live["telegram"].get("enrolled") is True
        voice.validate_runtime(cfg, telegram_enrolled=telegram_enrolled)
        rows.append(_c("config",OK,"JSON5 valid: "+tilde(str(preferences.path()))))
        from .quota import switch_at
        bad=switch_at(cfg)[1]
        if bad:
            rows.append(_c("quota-switch",WARN,"outside 50–99, default used: "+", ".join(bad),"agentj config set "+bad[0]+" 95"))
        if preferences.get(cfg,'voice.tts.mode')=='host' and provider=='command':
            rows.append(_c("voice-command",OK,"local speech command is available; stdout/stderr stay private"))
    except preferences.ConfigError as e:
        rows.append(_c("config",FAIL,str(e),"agentj config validate --json; agentj config rollback"))
    except PermissionError as e:
        rows.append(_denied("config", e))
    except OSError:
        rows.append(_c("config",FAIL,"configuration unreadable","agentj config validate --json"))
    hw=voice.hardware()
    rows.append(_c("hardware",OK,json.dumps(hw,ensure_ascii=False)))
    return rows


def _config_row(cid: str, reason: str, status: str, hint: str = "") -> dict:
    """0387: a main-config / work-root finding as one fixed owner-readable sentence (update.MAIN_CONFIG_REASONS) plus its
    closed word; never a path, an exception text or the owner's own setting."""
    zh, en = update.MAIN_CONFIG_REASONS[reason]
    return {**_c(cid, status, zh + " / " + en, hint), "config_reason": reason}


def _owner_text(path) -> str:
    """An owner file read for an ASCII marker: their own encoding (GBK, UTF-16 …) is never a fault of ours."""
    return path.read_bytes().decode("utf-8", "replace")


def _launch_audit(st, cfg):
    """(ok, reason) of the latest main-Agent launch, or None for a harness with no launch audit (P359 core runs in serve)."""
    from . import main_identity
    if cfg.get("kind") not in main_identity.MECHANISMS:
        return None
    return main_identity.latest_audit(st, cfg)


def check_main_identity(st):
    from . import main_identity, preferences, wizard
    rows = []
    try:
        version = main_identity.verify_core()["version"]
    except main_identity.IdentityError:
        return [_c("main-core", FAIL, "Packaged main-Agent core integrity failed", "Repair with a trusted package from agentj.app")]
    rows.append(_c("main-core", OK, f"Packaged EN/ZH main-Agent core v{version}: pinned hashes verified"))
    try:
        exists = st.exists()
        try:
            state_cfg = st.config() if exists else {}
        except PermissionError:
            raise
        except (OSError, ValueError):
            return rows + [_config_row("main-config", "host_state_unreadable", FAIL, "agentj doctor; 请客服帮忙 / ask support")]
        legacy = state_cfg.get("agent") if isinstance(state_cfg, dict) else None    # pre-0.10 installs wrote "agent": null
        old = legacy.get("dir") if isinstance(legacy, dict) and isinstance(legacy.get("dir"), str) and legacy.get("dir") else None
        try:
            prefs = preferences.effective(st)
            cfg = st.agent_config() if exists else None
            pref = preferences.get(prefs, "agent.working_root", "")
            pif = preferences.get(prefs, "agent.private_instructions_file", "")
        except (PermissionError, preferences.ConfigError, UnicodeDecodeError) as e:   # GBK etc.: an owner edit, not ours
            if isinstance(e, PermissionError) and _fenced():
                raise
            # The `config` row names the entry; here the work folder is still checked from the host's own record.
            rows.append(_config_row("main-config", "settings_unreadable" if isinstance(e, PermissionError) else "settings_invalid",
                                    WARN, "agentj config validate --json"))
            cfg, pref, pif = None, "", ""
        root = main_identity.working_root(cfg or {"working_root": pref or old or "~/coding"})
        from .working_root import protected_macos, MACOS_HINT
        private = protected_macos(root)
        if private:
            rows.append(_c("work-root-privacy", WARN, "macOS 受保护工作文件夹 / macOS protected work folder", MACOS_HINT))
        try:
            _check_work_root(st, root, cfg, pref, rows, wizard)
        except OSError as e:     # incl. PermissionError: macOS privacy or modes, never a package fault
            if isinstance(e, PermissionError) and _fenced():
                raise
            rows.append(_config_row("work-root", "root_unreadable", FAIL, MACOS_HINT if private else
                                    "检查工作文件夹的读写权限 / Check the work folder's permissions"))
        if pif:
            from . import private_instructions
            got = private_instructions.load(pif)
            rows.append(_c("private-instructions", OK if got["ok"] else WARN,
                           "Owner private instructions file: " + ("loaded" if got["ok"] else "not loaded (" + got["reason"] + ")") + "; text only, no permission change",
                           "" if got["ok"] else "agentj config private-instructions status"))
        if cfg:
            audit = _launch_audit(st, cfg)
            if audit is None:
                rows.append(_c("main-inject", OK, "This harness builds the identity inside Agent J; no launch record to compare"))
            else:
                ok, reason = audit
                refresh = reason == "restart main Agent: identity metadata differs"
                status = OK if ok else WARN if reason.startswith("no verified main Agent launch") or refresh else FAIL
                waiting = not ok and reason.startswith("no verified main Agent launch")
                detail = "服务重启后还没收到手机消息，从手机发一句话即可完成验证 / No phone message since the service restarted; send one message from your phone to verify." if waiting else reason
                if refresh:
                    detail = "升级后从手机发一句话即可验证新身份；共享 Claude 需新会话或 /clear 后生效 / After upgrading, send one phone message to verify the new identity; shared Claude needs a new session or /clear."
                rows.append(_c("main-inject", status, detail, "从手机发一句话 / Send a message from your phone" if waiting else "Restart serve and send a message" if not ok else ""))
        if old and str(pathlib.Path(old).expanduser().resolve()) != str(root):
            rows.append(_c("root-migrate", WARN, "Old files were kept in the previous work folder", "Review CEO roster and paths; no automatic move"))
    except PermissionError as e:
        rows.append(_denied("main-config", e))
    except (main_identity.IdentityError, preferences.ConfigError, OSError, ValueError):
        rows.append(_config_row("main-config", "identity_unbuildable", FAIL,
                                "Run agentj config validate --json and check the configured working root"))
    return rows


def _check_work_root(st, root, cfg, pref, rows, wizard):
    code = "root_home" if root == pathlib.Path.home().resolve() else "root_system" if root == pathlib.Path(root.anchor) else None
    if code:
        from .main_identity import _BLOCK_WHY
        from .work_root_fix import is_shared, PHONE
        if cfg and is_shared(cfg):
            rows.append(_c("work-root", WARN, code + ": " + _BLOCK_WHY[code][1],
                           "共享会话不做这项检查 / Shared sessions skip this check; before going independent: agentj agent <kind> --dir <folder>"))
            return
        rows.append(_c("work-root", FAIL if cfg else WARN, code + ": " + _BLOCK_WHY[code][1],
                       "手机：%s / Phone: %s; or agentj agent <kind> --dir <folder>" % PHONE))
        return
    try:
        root.stat()          # is_dir() swallows EPERM: macOS privacy must read as unreadable, not as "missing"
    except (FileNotFoundError, NotADirectoryError):
        pass
    if not root.is_dir():
        rows.append(_c("work-root", FAIL if cfg or pref else WARN, "Working root is missing", "agentj init --working-root ~/coding"))
        return
    from .fence import protected_paths
    protected = any(root == pathlib.Path(p).resolve() or pathlib.Path(p).resolve() in root.parents for p in protected_paths(st))
    if protected:
        rows.append(_c("work-root", FAIL, "Working root is inside a protected Agent J path", "Choose your coding root"))
        return
    marked = {name: (root / name).is_file() and "agentj:main-core" in _owner_text(root / name) for name in ("CLAUDE.md", "AGENTS.md")}
    refs = all(marked.values())
    rows.append(_c("work-root", OK if refs and pref else WARN, tilde(str(root)),
                   "agentj init --working-root <existing root>; existing files stay put" if not refs or not pref else ""))
    # An unrelated owner manifest is not an Agent J contract until the
    # root adopts our core reference or explicitly declares main_agent.
    # Migration records its location; it never forces a rewrite.
    adopted = any(marked.values())
    own_structure = False
    try:
        structure = json.loads((root / "documentation/STRUCTURE.json").read_bytes())
        own_structure = isinstance(structure, dict) and structure.get("main_agent") is True
        adopted = adopted or own_structure
    except (OSError, ValueError):
        own_structure = adopted
    for check in wizard.doctor(root):
        name = check.get("name", "")
        if check.get("status") == FAIL and name.startswith(("main", "workflow", "structure")):
            foreign_structure = name == "structure" and (root / "documentation/STRUCTURE.json").exists() and not own_structure
            strict = adopted and not foreign_structure
            rows.append(_c("root-" + name, FAIL if strict else WARN,
                           check.get("detail", "Invalid root structure") if strict else "沿用你自己的文档结构，Agent J 不改 / Keeping your own document structure; Agent J does not change it",
                           check.get("hint", "agentj wizard doctor") if strict else "Review root entries and CEO roster; no automatic move or overwrite"))


def check_skills(home=None) -> dict:
    """Report automatic bundled skill updates, without a per-skill decision queue."""
    from . import personalize, preferences
    try:
        try:language=preferences.get(preferences.read()[1],'appearance.language','zh')
        except (OSError,preferences.ConfigError):language='zh'
        rows=personalize.status(home)
        ready=all(r['installed'] for r in rows)
        detail=personalize.summary(home,language)
        if not ready:
            detail='Built-in skills update automatically at service startup; user configuration is preserved' if language=='en' else '内置技能将在服务启动时自动更新，用户配置原样保留，旧逻辑另存备份'
        return _c('skills', OK if ready else WARN, detail)
    except OSError:
        return _c('skills', WARN, '内置技能将在服务启动时自动更新 / Built-in skills update automatically at service startup')


def check_local_patches() -> dict:
    """An owner inventory finding never rolls a verified package back."""
    from . import local_patches
    result = local_patches.check()
    count = len(result['patches']) + len(result['features'])
    clean = result['status'] in ('ok', 'empty') and count == 0
    detail = ('本机补丁只读盘点 / Local patch inspection: ' + result['status']
              + f"; {count} records; " + ', '.join(f"{k}={v}" for k,v in sorted(result['counts'].items())))
    return _c('local-patches', OK if clean else WARN, detail,
              '' if clean else 'agentj local check — review only; no patch applied or official fix verified')


for _name in [n for n in list(globals()) if n.startswith("check_") and callable(globals()[n])]:
    globals()[_name] = _tolerant(_name, globals()[_name])
del _name
