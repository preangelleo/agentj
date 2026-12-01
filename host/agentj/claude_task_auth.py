"""Passive comparison of the active Claude process and scheduled tasks' native sign-in."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import sys
import time

from . import claude_live, fence

WARN_DAYS = 7
DAY_MS = 86_400_000
MAX_STORE_BYTES = 64 * 1024

BACKGROUND = {
    "missing": ("后台未在其配置目录找到保存的 Claude 订阅登录", "No saved Claude subscription sign-in in the background configuration"),
    "renewal_ended": ("后台保存的 Claude 订阅登录已过续期截止时间", "The saved background Claude subscription sign-in is past its renewal deadline"),
    "renewal_soon": ("后台保存的 Claude 订阅登录将在 7 天内到续期截止时间", "The saved background Claude subscription sign-in reaches its renewal deadline within 7 days"),
    "access_ended": ("后台保存的 Claude 访问凭据已过期，且没有续期凭据", "The saved background Claude access credential has expired and has no refresh credential"),
    "stored": ("后台有保存的 Claude 订阅登录，未验证模型服务是否接受", "A saved background Claude subscription sign-in is present; provider acceptance is unverified"),
    "unverified": ("无法安全核对后台保存的 Claude 订阅登录", "The saved background Claude subscription sign-in could not be verified safely"),
}
MAIN = {
    "env_oauth": ("常驻 Claude 启动时带有 CLAUDE_CODE_OAUTH_TOKEN，后台任务不会继承", "Resident Claude starts with CLAUDE_CODE_OAUTH_TOKEN, which background tasks do not inherit"),
    "env_api": ("常驻 Claude 启动时带有 Anthropic API 凭据环境变量，后台任务不会继承", "Resident Claude starts with an Anthropic API credential variable, which background tasks do not inherit"),
    "other_config": ("常驻 Claude 与后台的配置目录不同", "Resident and background Claude use different configuration directories"),
    "same_config": ("常驻 Claude 与后台指向相同配置目录", "Resident and background Claude point to the same configuration directory"),
    "unobserved": ("未能核实常驻 Claude 的进程环境", "The resident Claude process environment could not be verified"),
}
ACTION = ("若后台任务使用 Claude 订阅，请在 Agent J 主机上用后台配置目录运行 claude auth login，然后重跑体检。",
          "If background tasks use a Claude subscription, run claude auth login for the background configuration on the Agent J host, then rerun doctor.")
RENEWAL = {"renewal_ended", "renewal_soon", "access_ended"}
SPLIT = {"env_oauth", "env_api", "other_config"}


def supported() -> bool:
    from . import olares_probe
    return sys.platform.startswith("linux") and not fence.inside() and not olares_probe.required()


def _config(env) -> Path | None:
    home = Path(env.get("HOME") or "~")
    config = Path(env.get("CLAUDE_CONFIG_DIR") or home / ".claude")
    return config if config.is_absolute() and ".." not in config.parts else None


def _main_environment(host) -> dict | None:
    from .core import process_evidence
    kind, agent = claude_live.where(host)
    if kind == "none":
        return None
    if kind in ("owned", "native"):
        child = getattr(agent, "proc" if kind == "owned" else "native", None)
        if child is None or child.returncode is not None:
            return None
        pid, registered_start = child.pid, None
    else:
        from .shared import _same_process
        session = getattr(agent, "session", None) or {}
        pid, registered_start = session.get("pid"), session.get("procStart")
        if not registered_start or not _same_process(session):
            return None
    before = process_evidence.row(pid)
    if before is None or (registered_start and not process_evidence.start_matches(registered_start, before)):
        return None
    env = claude_live.process_env(pid)
    return env if before == process_evidence.row(pid) else None


def _store(config: Path, home: Path, workspace: str | None, now: float) -> str:
    """Read only the service's own native store. Never inspect a path supplied by a different process."""
    from .keys_found import open_dir, Unsafe

    def private_file(info) -> bool:
        return (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1
                and not info.st_mode & 0o077 and info.st_size <= MAX_STORE_BYTES)

    try:
        if workspace:
            work = Path(workspace).resolve()
            if config.is_relative_to(work) and not home.resolve().is_relative_to(work):
                return "unverified"
        directory = open_dir(str(config))
        try:
            parent = os.fstat(directory)
            if parent.st_uid != os.getuid() or parent.st_mode & 0o022:
                return "unverified"
            name = ".credentials.json"
            before = os.stat(name, dir_fd=directory, follow_symlinks=False)
            if not private_file(before):
                return "unverified"
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY |
                         getattr(os, "O_NOATIME", 0), dir_fd=directory)
            with os.fdopen(fd, "rb") as file:
                info = os.fstat(file.fileno())
                if not private_file(info) or not os.path.samestat(before, info):
                    return "unverified"
                data = file.read(MAX_STORE_BYTES + 1)
                after = os.stat(name, dir_fd=directory, follow_symlinks=False)
                if (before.st_dev, before.st_ino, before.st_ctime_ns) != (after.st_dev, after.st_ino, after.st_ctime_ns):
                    return "unverified"
        finally:
            os.close(directory)
        doc = json.loads(data) if len(data) <= MAX_STORE_BYTES else None
    except FileNotFoundError:
        return "missing"
    except Unsafe as exc:
        return "missing" if exc.why == "missing" else "unverified"
    except (OSError, ValueError, RuntimeError):
        return "unverified"
    if not isinstance(doc, dict):
        return "unverified"
    oauth = doc.get("claudeAiOauth")
    if oauth is None:
        return "missing"
    if not isinstance(oauth, dict) or not isinstance(oauth.get("accessToken"), str) or not oauth["accessToken"]:
        return "unverified"
    refresh = isinstance(oauth.get("refreshToken"), str) and bool(oauth["refreshToken"])
    access, renewal = oauth.get("expiresAt"), oauth.get("refreshTokenExpiresAt")
    if refresh and type(renewal) is int and 0 < renewal <= now + 3650 * DAY_MS:
        # Claude ignores renewal metadata when the access deadline is more than a day beyond it.
        if type(access) is not int or access <= renewal + DAY_MS:
            if now >= renewal:
                return "renewal_ended"
            if renewal - now <= WARN_DAYS * DAY_MS:
                return "renewal_soon"
    if not refresh and type(access) is int and 0 < access <= now:
        return "access_ended"
    return "stored"


def inspect(host, *, now=None) -> dict | None:
    agent = getattr(host, "agent", None)
    if getattr(agent, "kind", None) != "claude":
        return None
    if not supported():
        return {"background": "unverified", "main": "unobserved"}
    cfg = getattr(agent, "cfg", None) or {}
    task = fence.auxiliary_environment(os.environ, "claude")
    task = fence.launch_environment(task, cfg.get("docker", False), "claude")
    config = _config(task)
    background = (_store(config, Path(task.get("HOME") or "~"), cfg.get("dir"),
                         (time.time() if now is None else now) * 1000) if config else "unverified")
    main_env = _main_environment(host)
    if main_env is None:
        main = "unobserved"
    elif any(main_env.get(key) and not task.get(key) for key in claude_live.OUTRANK):
        main = "env_api"
    elif main_env.get(claude_live.TOKEN) and not task.get(claude_live.TOKEN):
        main = "env_oauth"
    elif (main_config := _config(main_env)) is None or config is None:
        main = "unobserved"
    else:
        try:
            # Resolve aliases only to compare the declarations. This path is never used for a store read.
            main = "same_config" if main_config.resolve() == config.resolve() else "other_config"
        except (OSError, RuntimeError):
            main = "unobserved"
    return {"background": background, "main": main}


def codes(value) -> tuple[str, str]:
    if isinstance(value, dict):
        background, main = value.get("background"), value.get("main")
        if isinstance(background, str) and background in BACKGROUND and isinstance(main, str) and main in MAIN:
            return background, main
    return "unverified", "unobserved"


def summary(background: str, main: str, lang: str) -> str:
    i = int(lang == "en")
    return f"{BACKGROUND[background][i]}。{MAIN[main][i]}。" if not i else f"{BACKGROUND[background][i]}. {MAIN[main][i]}."


def actionable(background: str, main: str) -> bool:
    return background in RENEWAL or (background == "missing" and main in SPLIT)
