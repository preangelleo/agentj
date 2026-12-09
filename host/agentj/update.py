"""Host upgrades. F14: explicit apply needs no interactive terminal.
F12 codes remain an optional compatibility path; native filesystem limits remain.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import DIST, __version__
from .envcompat import getenv

REPO = "https://github.com/preangelleo/agentj"
SPEC = f"git+{REPO}#subdirectory=host"


def spec_at(version: str | None) -> str:
    if version and parse(version) is not None:
        return f"git+{REPO}@v{version}#subdirectory=host"
    return SPEC
LATEST_URL = "https://raw.githubusercontent.com/preangelleo/agentj/main/host/agentj/__init__.py"
URL_ENV = "AGENTJ_UPDATE_URL"     # tests / mirrors; "off" disables every check
TIMEOUT = 6
MAX_BYTES = 64 * 1024
DAY = 24 * 3600
_VER_RE = re.compile(r'^__version__\s*=\s*["\']([0-9A-Za-z.+-]{1,32})["\']\s*$', re.M)
_PARSE_RE = re.compile(r"^(\d+)\.(\d+)(?:\.(\d+))?(?:(a|b|rc)(\d+))?(?:\.dev(\d+))?(\+[0-9A-Za-z.]+)?$")


def parse(v: str) -> tuple | None:
    m = _PARSE_RE.match((v or "").strip())
    if not m:
        return None
    major, minor, patch, pre, pre_n, dev, local = m.groups()
    rank = {"a": 0, "b": 1, "rc": 2, None: 3}[pre]
    return (int(major), int(minor), int(patch or 0), -1 if dev is not None and pre is None else rank,
            int(pre_n or 0), int(dev) if dev is not None else 1 << 30, not local)


def compare(a: str, b: str) -> int | None:
    """-1 / 0 / 1, or None when either version is not understood."""
    pa, pb = parse(a), parse(b)
    if pa is None or pb is None:
        return None
    return (pa > pb) - (pa < pb)


LOOPBACK = ("127.0.0.1", "localhost")


def latest_url() -> str | None:
    u = getenv(URL_ENV) or LATEST_URL
    if u == "off":
        return None
    p = urllib.parse.urlparse(u)
    if p.scheme == "https" or (p.scheme == "http" and p.hostname in LOOPBACK):
        return u
    return None


class SecureRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect to an unencrypted endpoint (refused before any request). Only HTTPS targets are followed;
    the one exception is the local development origin (http://localhost → http://localhost, see latest_url)."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = urllib.parse.urlparse(req.full_url), urllib.parse.urlparse(newurl)
        local = old.scheme == new.scheme == "http" and old.hostname in LOOPBACK and new.hostname in LOOPBACK
        if new.scheme != "https" and not local:
            raise ValueError("insecure_update_redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def open_download(req, *, timeout):
    return urllib.request.build_opener(SecureRedirect()).open(req, timeout=timeout)


def fetch_latest(timeout: float = TIMEOUT) -> tuple[str | None, str]:
    """(version, "ok") or (None, why): "off" · "network" · "http_<code>" · "unparsable"."""
    url = latest_url()
    if not url:
        return None, "off"
    req = urllib.request.Request(url, headers={"user-agent": f"{DIST}/{__version__} (update check)"})
    try:
        with open_download(req, timeout=timeout) as r:
            body = r.read(MAX_BYTES + 1)
            expected = r.headers.get('Content-Length')
            if expected is not None and expected.isdecimal() and len(body) < int(expected):
                return None, 'network'
    except urllib.error.HTTPError as e:
        e.close()
        return None, f"http_{e.code}"
    except Exception:  # noqa: BLE001 — offline, DNS, TLS, proxy, timeout: all mean "could not find out"
        return None, "network"
    m = _VER_RE.search(body[:MAX_BYTES].decode("utf-8", "replace"))
    if not m or parse(m.group(1)) is None:
        return None, "unparsable"
    return m.group(1), "ok"


# ------------------------------------------------------------------ how this copy was installed
LEGACY_DIST = "agentjarvis-host"     # ≤ 0.9 distribution name: a tool env under that name is re-installed as agentj


def _uv_tool_name(prefix: str) -> str | None:
    """The name the uv tool was installed under (receipt's first requirement), else the tool folder's name."""
    try:
        import tomllib
        with open(os.path.join(prefix, "uv-receipt.toml"), "rb") as f:
            req = (tomllib.load(f).get("tool") or {}).get("requirements") or []
        if req and isinstance(req[0], dict) and isinstance(req[0].get("name"), str):
            return req[0]["name"]
    except (OSError, ValueError, ImportError, AttributeError):
        pass
    return os.path.basename(os.path.normpath(prefix)) or None


def market_managed(prefix=None) -> bool:
    """Existing Market chart layout, not a guess based on Linux, Router or missing systemd."""
    return (sys.platform == "linux" and os.path.realpath(prefix or sys.prefix) == "/opt/agentj"
            and all((Path("/opt/agentj-olares") / n).is_file()
                    for n in ("entry.sh", "setup_page.py", "serve_env.py")))


def market_text(lang="zh") -> str:
    return ("Agent J is managed by Olares Market. Open Market → Manage → Updates → Agent J to upgrade."
            if lang == "en" else "Agent J 由 Olares 应用市场管理。请打开应用市场 → 管理 → 更新 → Agent J 升级。")


def market_result() -> dict:
    return {"result": "refused", "reason": "market_managed", "exit": 2,
            "from": __version__, "to": None, "service": "unchanged"}


def require_native_install(info=None):
    if (info or {}).get("kind") == "olares" or market_managed():
        raise ValueError("market_managed")


def install_kind(prefix: str | None = None) -> dict:
    prefix = prefix or sys.prefix
    if market_managed(prefix):
        return {"kind": "olares", "where": prefix, "legacy": False}
    if os.path.isfile(os.path.join(prefix, "uv-receipt.toml")):
        return {"kind": "uv", "where": prefix, "legacy": _uv_tool_name(prefix) == LEGACY_DIST}
    if os.path.isfile(os.path.join(prefix, "pipx_metadata.json")):
        spec, pkg = SPEC, None
        try:
            with open(os.path.join(prefix, "pipx_metadata.json")) as f:
                m = json.load(f).get("main_package") or {}
            if isinstance(m.get("package_or_url"), str) and m["package_or_url"]:
                spec = m["package_or_url"]
            pkg = m.get("package") if isinstance(m.get("package"), str) else None
        except (OSError, ValueError, AttributeError):
            pass
        legacy = pkg == LEGACY_DIST or os.path.basename(os.path.normpath(prefix)) == LEGACY_DIST
        return {"kind": "pipx", "where": prefix, "spec": SPEC if legacy else spec, "legacy": legacy}
    from .agent import source_root
    src = source_root()
    if src and os.path.isfile(os.path.join(src, "bin", "agentj")) and os.path.isfile(os.path.join(src, "pyproject.toml")):
        return {"kind": "checkout", "where": src, "legacy": False}
    return {"kind": "pip", "where": prefix, "legacy": False}


INSTALLER_PATH = os.pathsep.join(("/usr/local/bin", "/opt/homebrew/bin", "/usr/bin", "/bin"))


def program_missing(program: str) -> FileNotFoundError:
    """vr-update-air-fnf-1209: the upgrade needs `program` and no usable copy was found. A plain FileNotFoundError (every
    existing handler and type-name mapping keeps working) carrying `program`, a fixed name, so the receipt and host.log
    can say which program."""
    from .upgrade_diag import MISSING_PROGRAMS
    error = FileNotFoundError(f"verified {program} unavailable")
    error.program = program if program in MISSING_PROGRAMS else None
    return error


def discover_installer(name: str) -> str | None:
    from .fence import serving, syswhich, trusted
    if serving():   # SECURITY-1205 r3: only a verified system copy; the bootstrap store and user folders are Agent-writable
        found = syswhich(name)
        if found:
            return found
        for directory in INSTALLER_PATH.split(os.pathsep):
            candidate = shutil.which(name, path=directory)
            if candidate and trusted(candidate):
                return os.path.realpath(candidate)
        return None
    if name == 'uv':
        from . import service_uv
        home = Path.home()
        private = service_uv.executable(home)
        if private:
            return private
        # A long-running daemon can retain a formerly valid directory in PATH.
        entries = os.get_exec_path()
        clean = [entry for entry in entries if not service_uv.reserved(entry, home)]
        if clean != entries:
            found = shutil.which(name, path=os.pathsep.join(clean)) if clean else None
            return found or shutil.which(name, path=INSTALLER_PATH)
    return shutil.which(name) or shutil.which(name, path=INSTALLER_PATH)


def installer_binary(name: str, *, fetch: bool = False, retry=None) -> str:
    """Prefer the authenticated repair runtime, then standard executable discovery. `fetch` (upgrade workers and the
    explicit repair only, never the serve loop): in serve, a missing uv is downloaded as the pinned, hash-checked copy
    into the hidden state folder, within `retry` (the caller's lease-bound PreparationRetry) or a fresh one. A failed
    download raises its own PreparationFailure (network vs. a changed file stay distinguishable)."""
    from .fence import serving
    if serving():   # SECURITY-1205: never run a uv a fenced Agent could write — only the pinned copy in the hidden state folder
        from .state_paths import state_dir
        from .upgrade_uv import serve_uv
        found = (name == 'uv' and serve_uv(state_dir())) or discover_installer(name)
        if found:
            return found
        if name == 'uv' and fetch:      # upgrade-uv-hotfix-1209
            from .upgrade_wheels import PreparationRetry
            found = serve_uv(state_dir(), retry=retry or PreparationRetry())
            if found:
                return found
        raise program_missing(name)
    found = discover_installer(name)
    if found:
        return found
    locations = ('.local/bin', '.cargo/bin') if name == 'uv' else ('.local/bin',)
    for directory in locations:
        candidate = Path.home() / directory / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    if name == 'uv':
        from . import service_uv
        if any(service_uv.reserved(entry, Path.home()) for entry in os.get_exec_path()):
            raise program_missing('uv')
    return name


def commands(info: dict, latest: str | None = None) -> list[list[str]]:
    """The upgrade, as argv lists run one after the other (stop at the first failure). With `latest` known, uv / pipx / pip
    install exactly the tag `v<latest>` (spec_at) — the version the check reported, also for a copy pinned to an older tag."""
    require_native_install(info)
    k = info["kind"]
    pinned = spec_at(latest) if latest else None
    if k == "uv":
        uv = installer_binary("uv")
        if info.get("legacy"):         # registered as agentjarvis-host: `upgrade` cannot rename a tool — reinstall it
            return [[uv, "tool", "uninstall", LEGACY_DIST], [uv, "tool", "install", pinned or SPEC]]
        if pinned:
            return [[uv, "tool", "install", "--force", pinned]]
        return [[uv, "tool", "upgrade", DIST]]
    if k == "pipx":
        px = installer_binary("pipx")
        if info.get("legacy"):
            return [[px, "uninstall", LEGACY_DIST], [px, "install", pinned or SPEC]]
        return [[px, "install", "--force", pinned or info.get("spec") or SPEC]]
    if k == "checkout":
        src = info["where"]
        return [[installer_binary("git"), "-C", src, "pull", "--ff-only"],
                [installer_binary("uv"), "sync", "--project", src]]
    return [[os.path.join(info["where"], "bin", "python"), "-m", "pip", "install", "--upgrade", pinned or SPEC]]


def verified_plan(st, info, target):
    """Shared /update and nightly published-wheel signature/hash boundary.
    Stage public artifacts outside host secret state so an authorized fenced
    Agent can still upgrade its writable package without accessing host keys.
    """
    from pathlib import Path
    from .state import State
    from . import auto_update
    require_native_install(info)
    from .upgrade_owner import blocked
    if blocked(gate=True):
        raise ValueError('not_owner')
    return auto_update.install_commands(info, verified_wheel(target))


def upgrade_cache_root():
    """(folder, kind): $XDG_CACHE_HOME/agentj-upgrade (kind `xdg`) else ~/.cache/agentj-upgrade (`home`)."""
    from pathlib import Path
    xdg = os.environ.get('XDG_CACHE_HOME')
    return (Path(xdg) if xdg else Path.home()/'.cache') / 'agentj-upgrade', 'xdg' if xdg else 'home'


def _private_tmp_cache():
    """#0307: a fresh 0700 folder only this account owns (mkdtemp under $TMPDIR — never a fixed, guessable name)."""
    import tempfile
    from pathlib import Path
    from .state import State
    return State(Path(tempfile.mkdtemp(prefix='agentj-upgrade-')))


def verified_wheel(target):
    """The published, hash + signature + identity verified wheel for `target`. #0307: when the cache folder cannot be
    written (an earlier `sudo` run left it to root; a 0.28.6 paid host failed here with EACCES after the hashes matched)
    the same verified bytes go to a private temporary folder instead — no sudo, no check skipped."""
    from .state import State
    from . import auto_update
    root, kind = upgrade_cache_root()
    from .upgrade_owner import foreign_tree
    if foreign_tree(root):      # 0395: another account's folder is neither read nor staged in — the private folder at once
        return auto_update.cached_wheel(_private_tmp_cache(), target, require_signature=True, path_kind=kind)
    try:
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError:
        pass                    # cached_wheel reads a miss, then stores through the fallback below
    return auto_update.cached_wheel(State(root), target, require_signature=True, fallback=_private_tmp_cache,
                                    path_kind=kind)


def new_argv(info: dict) -> list[str]:
    """How to start the freshly installed agentj after `commands(info)` ran. A legacy uv / pipx reinstall deleted the venv
    this process runs from, so the new `agentj` is looked up on PATH; otherwise this very venv (upgraded in place)."""
    from .service import agentj_argv
    if info.get("legacy"):
        exe = shutil.which("agentj")
        if exe:
            return [exe]
    return agentj_argv()


def _pinned(run):
    """P423 (#193): `run` that starts an installer Command with the variables it carries (auto_update.install_env: the uv
    tool directory of the running venv); a plain argv runs as before."""
    from .auto_update import run_env, uv_install_umask

    def go(cmd, **kw):
        uv_install_umask(cmd, kw)
        env = run_env(cmd)
        return run(cmd, **kw, **({"env": env} if env is not None and "env" not in kw else {}))
    return go


_install_sleep = time.sleep          # 0334: test seams for the install retry below
_install_clock = time.monotonic


def artifact_store(st, fenced=False):
    """0334 r2: the install-artifact store root — the Agent J state directory, which the Agent fence hides (empty mount),
    so pinning + installing happen only in the unfenced host process. None inside the fence or without a state
    directory: those paths keep the pre-0334 behaviour (one attempt on the plan's own argv, no store, no retry)."""
    exists = getattr(st, "exists", None)
    if fenced or st is None or (callable(exists) and not exists()):
        return None
    return st.root


def _pin_plan_wheel(cmd, target, store):
    """0334 r2 (F1): the published plan's wheel → (command on the store copy, Pinned). The bytes pinned are the ones
    the verifier's own no-follow reader accepts now (auto_update.signed_cached_bytes), never what sits at the cache path.
    Anything missing fails closed: ValueError(ARTIFACT_CHANGED / ARTIFACT_UNAVAILABLE). Never the original argv."""
    from . import auto_update
    from .state import State
    idx = [i for i, a in enumerate(cmd) if isinstance(a, str) and a.endswith(".whl")]
    if len(idx) != 1:
        raise ValueError(auto_update.ARTIFACT_CHANGED)
    src = Path(cmd[idx[0]])
    if src.name != auto_update.artifact_name(target) or src.parent.name != "upgrade-cache":
        raise ValueError(auto_update.ARTIFACT_CHANGED)
    data = auto_update.signed_cached_bytes(State(src.parent.parent), target)
    if data is None and _loose_cache(src.parent):
        data = _restaged_signed_bytes(src, target)     # 0334 r3: a 0755 / symlinked cache folder (base upgraded there)
    if data is None:
        raise ValueError(auto_update.ARTIFACT_CHANGED)
    pin = auto_update.pin_artifact(data, target, store, signed=True)
    argv = list(cmd)
    argv[idx[0]] = str(pin.path)
    return (auto_update.Command(argv, cmd.env) if isinstance(cmd, auto_update.Command) else argv), pin


def _loose_cache(folder) -> bool:
    """The cache folder or its parent is a symlink, not ours, or open to group/other — the only refusals of
    signed_cached_bytes that a private re-staging can lift (the bytes are still verified there)."""
    import stat
    for d in (Path(folder).parent, Path(folder)):
        try:
            m = os.lstat(d)
        except OSError:
            return False
        if stat.S_ISLNK(m.st_mode) or m.st_uid != os.geteuid() or m.st_mode & 0o077:
            return True
    return False


def _restaged_signed_bytes(src, target):
    """Copy the wheel and its receipt (no-follow file reads) into a fresh private folder (_private_tmp_cache, 0700) and run
    the same sealed verifier reader there once; the folder is removed afterwards. → verified bytes or None."""
    from . import auto_update
    tmp = None
    try:
        wheel = auto_update.read_nofollow(src)
        receipt = auto_update.read_nofollow(Path(src).with_suffix(".verified.json"))
        tmp = _private_tmp_cache()
        cache = tmp.root / "upgrade-cache"
        cache.mkdir(mode=0o700)
        tmp.write_private(cache / Path(src).name, wheel)
        tmp.write_private((cache / Path(src).name).with_suffix(".verified.json"), receipt)
        return auto_update.signed_cached_bytes(tmp, target)
    except (OSError, ValueError):
        return None
    finally:
        if tmp is not None:
            shutil.rmtree(tmp.root, ignore_errors=True)


class InstallPaused(Exception):
    """The host stopped the update before starting another install command."""


def install_step(run, cmd, say, out: dict, target: str | None = None, store=None, *, sealed: bool = False,
                 lease_end=None, start_allowed=None) -> tuple[int, str, dict]:
    """0334 (ARCHITECTURE): one installer command with auto_update's retry rule — only a network-class
    dependency_download_failed is run again (INSTALL_RETRIES, INSTALL_BACKOFF, within auto_update.retry_limit). `sealed`:
    the wheel is pinned from the verifier's bytes into `store` and re-hashed before every attempt. `store` None (inside
    the fence, no state dir): one attempt. → (rc, redacted tail, closed fields; `_untouched` when no installer ran)."""
    from . import auto_update, upgrade_diag
    needs_uv = not cmd[0]
    if needs_uv and (store is None or not sealed):
        return 1, "", {"reason": "installer_missing", "_untouched": True}
    if store is None:
        if start_allowed is not None and not start_allowed():
            return 1, "", {"reason": "estop", "_untouched": True}
        keep = {}
        rc, tl = upgrade_diag.run_step(run, cmd, say, keep=keep)
        return rc, tl, ({**upgrade_diag.dependency_evidence(keep.get("raw") or tl, auto_update.run_env(cmd) or os.environ),
                         "retry_count": 0} if rc else {})
    from . import upgrade_wheels
    preparation = upgrade_wheels.PreparationRetry(_install_clock, _install_sleep, lease_end)
    pin = None
    if sealed:
        try:
            cmd, pin = _pin_plan_wheel(cmd, target, store)
            cmd = upgrade_wheels.prepare_update(cmd, pin, out.get('from', __version__), retry=preparation)
        except upgrade_wheels.PreparationFailure as error:
            return 1, "", {"reason": str(error), "retry_count": preparation.count, "_untouched": True, **error.fields}
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            failure = upgrade_wheels.local_preparation_failure(error)
            return 1, "", {"reason": str(failure), "retry_count": preparation.count, "_untouched": True, **failure.fields}
    if needs_uv:
        say("$ " + auto_update.command_line(cmd))
    if getattr(cmd, "uv_repaired", False):
        out["uv_repaired"] = True
    return _install_attempts(run, cmd, say, out, pin, preparation, start_allowed)


def _install_attempts(run, cmd, say, out, pin, preparation, start_allowed=None):
    from . import auto_update, upgrade_diag
    retries, keep = preparation.count, {}
    limit = preparation.deadline

    def step(r):
        if pin:
            auto_update.check_artifact(pin)          # before EVERY attempt (ValueError: changed / swapped)
        if start_allowed is not None and not start_allowed():
            raise InstallPaused()
        return upgrade_diag.run_step(r, cmd, say, keep=keep)

    def launch(c, **kw):
        # 0334 r3: read after the wait and the re-hash; an exhausted deadline launches nothing (never clamped to 1 s)
        left = limit - _install_clock()
        if left < auto_update.RETRY_FLOOR:
            raise auto_update.RetryExpired()
        return run(c, timeout=int(left), **kw)
    try:
        rc, tl = step(launch if retries or preparation.used else run)
    except InstallPaused:
        return 1, "", {"reason": "estop", "_untouched": True}
    except auto_update.RetryExpired:
        return 1, "", {"reason": "installer_timeout", "retry_count": retries, "_untouched": True,
                       "prepare_seconds": int(_install_clock() - preparation.started)}
    except subprocess.TimeoutExpired:
        if not (retries or preparation.used):
            raise
        return 124, "", {"reason": "installer_timeout", "retry_count": retries}
    except ValueError as error:
        return 1, "", {"reason": auto_update.ARTIFACT_CHANGED, "retry_count": retries, "_untouched": True,
                       **upgrade_diag.artifact_exception_fields(error)}
    while rc:
        fields = {**upgrade_diag.dependency_evidence(keep.get("raw") or tl, auto_update.run_env(cmd) or os.environ),
                  "retry_count": retries}
        if (upgrade_diag.installer_reason(stderr=tl) not in auto_update.RETRYABLE_INSTALL
                or retries >= auto_update.INSTALL_RETRIES):
            return rc, tl, fields
        wait = auto_update.INSTALL_BACKOFF[min(retries, len(auto_update.INSTALL_BACKOFF) - 1)]
        if _install_clock() + wait + auto_update.INSTALL_MIN_ATTEMPT > limit:
            return rc, tl, fields
        retries += 1
        say(f"  依赖下载失败（网络），{wait} 秒后重试 {retries}/{auto_update.INSTALL_RETRIES} / dependency download failed "
            f"(network); retry {retries}/{auto_update.INSTALL_RETRIES} in {wait} s")
        _install_sleep(wait)
        prev, keep = (rc, tl, fields), {}
        try:     # the timeout is taken when the installer starts, after the re-hash
            rc, tl = step(launch)
        except (auto_update.RetryExpired, InstallPaused):
            return prev                               # the previous failure stands; nothing more was launched
        except ValueError as error:
            return 1, "", {"reason": auto_update.ARTIFACT_CHANGED, "retry_count": retries,
                           **upgrade_diag.artifact_exception_fields(error)}
        except subprocess.TimeoutExpired as e:      # the retry's own share of the budget ran out: a failure, no further retry
            tl = (upgrade_diag.tail(getattr(e, "stderr", None) or "") or "TimeoutExpired: installer could not complete")
            return 124, tl, {**upgrade_diag.dependency_evidence(tl, auto_update.run_env(cmd) or os.environ),
                             "retry_count": retries}
    if retries:
        out["retry_count"] = retries
    return 0, tl, {}


def uv_tool_dir(environ: dict | None = None) -> str | None:
    """Where `uv tool install` puts tools with this environment (UV_TOOL_DIR, else $XDG_DATA_HOME/uv/tools, else
    ~/.local/share/uv/tools); None on Windows (not mirrored here)."""
    e = os.environ if environ is None else environ
    if os.name == "nt":
        return None
    if e.get("UV_TOOL_DIR"):
        return os.path.expanduser(e["UV_TOOL_DIR"])
    data = e.get("XDG_DATA_HOME") if os.path.isabs(e.get("XDG_DATA_HOME") or "") else os.path.expanduser("~/.local/share")
    return os.path.join(data, "uv", "tools")


VERIFY_KINDS = ("old_version", "other_version", "no_version", "exit_nonzero", "not_found", "not_runnable")


def version_diag(v, target: str, frm: str | None, info: dict, environ: dict | None = None) -> dict:
    from .upgrade_diag import tail
    out = {}
    if isinstance(v, OSError):
        kind = "not_found" if isinstance(v, FileNotFoundError) else "not_runnable"
    else:
        text = ((getattr(v, "stdout", None) or "") + "\n" + (getattr(v, "stderr", None) or ""))
        words = text.split()
        if getattr(v, "returncode", 0):
            kind = "exit_nonzero"
        elif frm and frm in words:
            kind = "old_version"
        elif any(parse(w) for w in words):
            kind = "other_version"
        else:
            kind = "no_version"
        t = tail(text)
        if t:
            out["stderr_tail"] = t
    detail = "verify: " + kind + (f" (exit {v.returncode})" if kind == "exit_nonzero" and isinstance(v.returncode, int) else "")
    if info.get("kind") == "uv" and info.get("where"):
        try:
            mine = os.path.realpath(os.path.dirname(os.path.normpath(os.path.abspath(info["where"]))))
            theirs = uv_tool_dir(environ)
            if theirs:
                out["tool_dir"] = "same" if os.path.realpath(theirs) == mine else "differs"
                detail += " · uv tool dir: " + out["tool_dir"]
        except (OSError, ValueError):
            pass
    return {**out, "verify": kind, "detail": detail}


def command_text(info: dict, latest: str | None = None) -> str:
    return " && ".join(shlex.join(c) for c in commands(info, latest))


def check(timeout: float = TIMEOUT) -> dict:
    """{"current", "latest", "status": "newer" | "current" | "ahead" | "unknown", "why", "install", "command"}."""
    info = install_kind()
    if info["kind"] == "olares":
        return {"current": __version__, "latest": None, "status": "market_managed",
                "why": "market_managed", "install": "olares", "command": ""}
    latest, why = fetch_latest(timeout)
    c = compare(latest, __version__) if latest else None
    status = "unknown" if c is None else {1: "newer", 0: "current", -1: "ahead"}[c]
    from .fence import serving
    # In the daemon this is a version lookup, including the one before /update starts its worker.
    # Building a shell hint there would require discovering an installer before the signed plan exists.
    command = "agentj update apply"
    if not serving():
        try:
            command = command_text(info, latest if status == "newer" else None)
        except FileNotFoundError:
            pass
    out = {"current": __version__, "latest": latest, "status": status, "why": why if status == "unknown" else "ok",
           "install": info["kind"], "command": command}
    return out


# ------------------------------------------------------------------ what each status means, in plain words (C-10 / S-8)
EXPLAIN = {
    "market_managed": market_text() + " / " + market_text("en"),
    "newer": "有新版本，Agent 自己运行 `agentj update apply`，重启并自检后回报。/ A newer version is available; the Agent upgrades, restarts and self-checks.",
    "current": "已经是最新版，不用做什么。/ Up to date. Nothing to do.",
    "ahead": "这台Agent J 主机上的版本比公开仓库里最新的发布版还新。这不是错误，不用做什么：通常是从 agentj.app 下载安装的版本比 GitHub "
             "上的副本先更新了。/ the Agent J host runs a newer build than the public repo's newest release. Not an error, nothing "
             "to do: usually it was installed from agentj.app before the GitHub copy caught up.",
    "unknown": "这次没查到最新版本。这不是错误，不用做什么：多半是网络不通或 GitHub 暂时连不上，过一会儿再运行 `agentj update check` "
               "就行。/ Could not check this time. Not an error, nothing to do: usually there is no network or GitHub could not "
               "be reached; run `agentj update check` again later.",
}
WHY = {"off": "检查已关闭 / checking is switched off (AGENTJ_UPDATE_URL=off)", "network": "网络不通 / no network",
       "unparsable": "看不懂返回的版本号 / the answer had no version",
       "local": "这是本地构建；同号正式版算更新 / a local build; the release of the same number counts as newer"}


# ------------------------------------------------------------------ daily check in `serve` (state: update.json, 0600)
def _rec_path(st):
    return st.root / "update.json"


def read_rec(st) -> dict:
    try:
        d = json.loads(_rec_path(st).read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def package_fingerprint() -> str | None:
    """Fingerprint version-bearing package data so a same-version disk edit cannot hide from serve."""
    import hashlib
    paths = (Path(__file__).with_name("__init__.py"), Path(__file__).with_name("config") / "schema.json",
             Path(__file__).with_name("config") / "defaults.json5")
    h = hashlib.sha256()
    try:
        for path in paths:
            data = path.read_bytes()
            h.update(str(path.name).encode())
            h.update(len(data).to_bytes(8, "big"))
            h.update(data)
    except OSError:
        return None
    return h.hexdigest()


DRIFT_MARKER = "package-drift-restart.json"


def drift_handoff(st, started_fingerprint, *, run=None) -> str | None:
    """0.30.23: the running serve finds a different package on disk (an upgrade replaced it but no restart followed).
    Hand the restart to the installed CLI's recovery worker — the same idle wait and live-version read-back as /update —
    once per package (a state marker keeps a failing hand-off from looping). Skipped while an upgrade or a scheduled
    restart is still in flight. → None (no drift / skipped) | "scheduled" | "failed"."""
    import time
    from . import auto_update, service, service_recovery
    disk = installed_version()
    now_fp = package_fingerprint()
    if disk is None or now_fp is None:
        return None
    if disk == __version__ and (started_fingerprint is None or now_fp == started_fingerprint):
        return None
    if auto_update.read(st, auto_update.JOB).get("phase") in ("installing", "installed", "rollback"):
        return None
    rec = service_recovery.read(st) or {}
    if (rec.get("target") == disk and rec.get("status") in ("pending", "waiting", "running")
            and time.time() - rec.get("at", 0) < service_recovery.READY_LIMIT + 300):
        return None
    marker = st.root / DRIFT_MARKER
    try:
        if json.loads(marker.read_text()).get("fingerprint") == now_fp:
            return None
    except (OSError, ValueError, AttributeError):
        pass
    st.write_private(marker, json.dumps({"fingerprint": now_fp, "version": disk, "running": __version__,
                                         "at": time.time()}).encode())
    st.log("package_drift", status="warning", action="restart")
    try:
        r = (run or subprocess.run)(service.agentj_argv() + ["service", "install", "--deferred", disk],
                                    stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
        ok = r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        ok = False
    st.log("package_drift", status="restart_scheduled" if ok else "restart_failed")
    return "scheduled" if ok else "failed"


def installed_version() -> str | None:
    """P238: the version on disk right now (the package's own __init__.py, read afresh). After `apply` installs a new copy
    the running serve still says its old __version__ until the recovery worker restarts it when idle."""
    try:
        m = _VER_RE.search(Path(__file__).with_name("__init__.py").read_text("utf-8", "replace")[:MAX_BYTES])
    except OSError:
        return None
    return m.group(1) if m else None


def phone_view(st) -> dict:
    """The phone's ⬆ row (serve's menu answer): running / on disk / latest published. `installed` differs from `current`
    only between an upgrade's install and serve's restart — the row then says it is installed, never 「authorize」 again."""
    out = {"current": __version__, "latest": read_rec(st).get("latest")}
    disk = installed_version()
    if disk and disk != __version__:
        out["installed"] = disk
    return out


def auto_enabled(st) -> bool:
    if market_managed():
        return False
    try:
        return st.config().get("update_check", True) is not False and latest_url() is not None
    except (OSError, ValueError):
        return False


def daily(st, now: float | None = None, fetch=fetch_latest) -> str | None:
    """At most one check per 24 h (persisted, so restarts do not re-check). Returns the phone notice text when a newer
    version shows up that the phones were not told about yet, else None."""
    now = time.time() if now is None else now
    rec = read_rec(st)
    if not auto_enabled(st) or now - float(rec.get("checked") or 0) < DAY:
        return None
    latest, why = fetch()
    rec.update({"checked": int(now), "latest": latest, "why": why})
    note = None
    if latest and compare(latest, __version__) == 1 and rec.get("notified") != latest:
        rec["notified"] = latest
        note = notice_text(latest)
    st.write_private(_rec_path(st), json.dumps(rec).encode())
    return note


def notice_text(latest: str) -> str:
    return (f"Agent J 有新版本 {latest}（本机 {__version__}）。请 Agent 自己运行 `agentj update apply`，重启并自检后回报。/ "
            f"Agent J {latest} is available (current {__version__}); ask the Agent to upgrade, restart and self-check.")


# ------------------------------------------------------------------ apply (human at a terminal only)
class Refused(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def preflight(stdin=None, stdout=None, prefix: str | None = None) -> None:
    """Only actual filesystem permissions can refuse an explicit apply."""
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    if not os.access(prefix or sys.prefix, os.W_OK):
        raise Refused("read_only")


REFUSED = {
    "read_only": "程序目录不可写，Agent 先检查当前权限和安装位置。/ Program directory is not writable; inspect permissions and installation location.",
}


# ------------------------------------------------------------------ authorized apply (F12, contract C1 / C3)
CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
CODE_RE = re.compile(r"^AJUP-[0-9A-HJKMNP-TV-Z]{5}(-[0-9A-HJKMNP-TV-Z]{5}){3}$")
PLACEHOLDER = "AJUP-XXXXX-XXXXX-XXXXX-XXXXX"          # the dry-run preview's stand-in (C4): never a real code
_SEP = r"[\s\-‐-―­]*"                  # spaces, line breaks, hyphens and dashes a mail client may put in
_CODE_FIND = re.compile(r"AJUP" + _SEP + _SEP.join([r"([0-9A-Z]{5})"] * 4) + r"(?![0-9A-Z])", re.I)
_TARGET_FIND = re.compile(r"(?:目标版本|target\s+version)\s*[:：]\s*v?(\d{1,4}\.\d{1,4}(?:\.\d{1,4})?(?:(?:a|b|rc)\d{1,4})?(?:\.dev\d{1,6})?)",
                          re.I)
MAX_MAIL = 256 * 1024
UPGRADED = "upgraded.json"        # serve's post-restart notice (state dir, 0600)
AUTH_REC = "upgrade-auth.json"    # the authorization this host spent: version + SHA-256 of the code, never the code
MARKER_TTL = 14 * DAY


def normalise_code(text) -> str | None:
    """`AJUP-…` in any case, with spaces / hyphens anywhere → the canonical code (C1), or None. Crockford reading: O → 0,
    I / L → 1 (the alphabet has none of them, so this only fixes a misread); U is never valid."""
    if not isinstance(text, str) or len(text) > 200:
        return None
    m = _CODE_FIND.fullmatch(text.strip())
    if not m:
        return None
    groups = [g.upper().translate(str.maketrans("OIL", "011")) for g in m.groups()]
    code = "AJUP-" + "-".join(groups)
    return code if CODE_RE.fullmatch(code) and code != PLACEHOLDER else None


def parse_email(text: str) -> dict:
    """The pasted upgrade email (zh or en, any client's formatting) → {"code", "version", "problem"}. problem: None ·
    "no_code" · "ambiguous_code" (two different codes) · "ambiguous_version". version is None when no target line was found
    (then --version or the latest release decides)."""
    codes, versions = set(), set()
    for m in _CODE_FIND.finditer(text or ""):
        c = normalise_code(m.group(0))
        if c:
            codes.add(c)
    for m in _TARGET_FIND.finditer(text or ""):
        v = m.group(1)
        if parse(v) is not None:
            versions.add(v)
    problem = ("no_code" if not codes else "ambiguous_code" if len(codes) > 1 else
               "ambiguous_version" if len(versions) > 1 else None)
    return {"code": next(iter(codes)) if len(codes) == 1 else None,
            "version": next(iter(versions)) if len(versions) == 1 else None, "problem": problem}


def read_email(src: str, stdin=None) -> str:
    """`--from-email <file>` / `-` (stdin). Bounded; undecodable bytes are replaced, never an error."""
    if src == "-":
        data = (stdin or sys.stdin).read(MAX_MAIL + 1)
        data = data.encode("utf-8", "replace") if isinstance(data, str) else data
    else:
        with open(os.path.expanduser(src), "rb") as f:
            data = f.read(MAX_MAIL + 1)
    if len(data) > MAX_MAIL:
        raise ValueError("too_large")
    return data.decode("utf-8", "replace")


def writable(prefix: str | None = None) -> bool:
    """Can this copy of agentj be replaced from here? (Inside the fence its venv and package are read-only.)"""
    if not os.access(prefix or sys.prefix, os.W_OK):
        return False
    info = install_kind(prefix)
    return info["kind"] != "checkout" or os.access(info["where"], os.W_OK)


def _code_hash(code: str) -> str:
    import hashlib
    return hashlib.sha256(code.encode()).hexdigest()


def _spent_here(st, code: str, version: str) -> bool:
    """This host already spent this code for this version (a rerun after a failed install or a restart that cut it short)."""
    try:
        d = json.loads((st.root / AUTH_REC).read_text())
    except (OSError, ValueError):
        return False
    return isinstance(d, dict) and d.get("version") == version and d.get("code_sha256") == _code_hash(code)


NO_MANAGER_EXIT = 78    # = service.NO_MANAGER_EXIT: the new CLI's `service install --deferred` found no systemd (P278)
NO_MANAGER_WHY = ("新版已装好，但这台Agent J 主机没有可用的 systemd，后台服务没法自动重启接管；没有回滚（回滚也一样没法重启）。按 fix 行开启 "
                  "systemd，或在运行 `agentj serve` 的终端里 Ctrl-C 后重新运行一次",
                  "the new version is installed, but the Agent J host has no usable systemd, so the background service could not "
                  "restart on it; no rollback (the old version could not restart either). Turn systemd on as the fix line says, or "
                  "Ctrl-C the terminal running `agentj serve` and run it again")


def no_manager(tail: str) -> dict:
    """P278: the result fields for 'installed, but no systemd to restart the service': which case (from the new CLI's own
    words) + its fix line; never a rollback."""
    from . import service
    reason = next((r for r in ("wsl_systemd_restart", "wsl_systemd_off", "no_systemd") if service.MESSAGES[r][:24] in (tail or "")), None)
    reason = reason or service.systemd_problem() or "no_systemd"
    reason = reason if reason in service.NO_MANAGER else "no_systemd"
    return {"service": "no_systemd", "rollback": "skipped", "detail": reason, "fix": service.MESSAGES[reason], "stderr_tail": tail}


def write_marker(st, frm: str | None, to: str, now: float | None = None, *, uv_repaired=False) -> None:
    marker = {"to": to, "at": int(time.time() if now is None else now)}
    if frm is not None:
        marker["from"] = frm
    if uv_repaired:
        marker["uv_repaired"] = True
    st.write_private(st.root / UPGRADED, json.dumps(marker).encode())


PENDING = "upgrade-pending.json"   # P142 (A12/B15): apply → recovery worker: from/to + the cached old wheel for rollback


def write_pending(st, frm: str, to: str, info: dict | None, old_wheel) -> None:
    """The recovery worker writes the phones' marker from this right before the restart (the marker is the last claim
    made), and rolls back to `old` when the new service does not come up. Paths and versions only."""
    st.write_private(st.root / PENDING, json.dumps({"from": frm, "to": to, "at": int(time.time()), "install": info,
                                                    "old": str(old_wheel) if old_wheel else None}).encode())


def read_pending(st, target: str) -> dict | None:
    try:
        rec = json.loads((st.root / PENDING).read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(rec, dict) or rec.get("to") != target or time.time() - rec.get("at", 0) > DAY:
        return None
    return rec


def _logged(st, ev, e) -> None:
    """P192 (B18): an upgrade-path error that is swallowed still leaves its type in host.log (never the message)."""
    try:
        if st.exists():
            st.log(ev, exception_type=type(e).__name__)
    except Exception:  # noqa: BLE001 — logging never breaks the upgrade
        pass


def rollback_wheel(st):
    """The running version's wheel, verified and cached (auto_update's: published bytes or the RECORD-verified installed
    files). None when it cannot be prepared (a source checkout, an editable install): the upgrade then has no rollback."""
    try:
        from . import auto_update
        return auto_update.cached_wheel(st, __version__, require_signature=False)
    except Exception as e:  # noqa: BLE001 — best effort: never blocks the upgrade itself (P192: but says why: rollback unavailable)
        _logged(st, "rollback_wheel_failed", e)
        return None


def roll_back(st, info: dict, wheel, frm: str, run, *, signed_only=False) -> bool:
    """Reinstall the cached old wheel (auto_update.install_commands, hash re-checked) and confirm `--version`. The marker
    and the pending record go: nothing may announce the failed version."""
    run = _pinned(run)          # P423 (#193): the old wheel goes back into the same uv tool directory
    try:
        from .credential_revoke import require_compatible_version
        require_compatible_version(st, frm)
        (st.root / UPGRADED).unlink(missing_ok=True)
        (st.root / PENDING).unlink(missing_ok=True)
        from . import auto_update as _au
        store = artifact_store(st)
        stored = _au.stored_artifact(store, frm, signed_only=signed_only) if store else None
        if stored:      # 0334 r2 (F5): the previous version's store copy, still matching its sidecar — no cache needed
            from . import upgrade_wheels
            for cmd in _au.ready_install_commands(info, stored.path):
                cmd = upgrade_wheels.for_rollback(cmd, stored)
                _au.check_artifact(stored)
                if run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True).returncode:
                    return False
            v = run(new_argv(info) + ["--version"], stdin=subprocess.DEVNULL, capture_output=True, text=True)
            return not v.returncode and frm in ((v.stdout or "") + " " + (v.stderr or "")).split()
        if not wheel:
            return False
        import hashlib
        from pathlib import Path
        from . import auto_update
        p = Path(wheel)
        if p != st.root / "upgrade-cache" / f"agentj-{frm}-py3-none-any.whl":
            return False
        # The legacy upgrade rollback may have a RECORD-verified, unsigned
        # current wheel. Explicit phone/CLI rollback never selects that lane.
        sealed_bytes = auto_update.signed_cached_bytes(st, frm)
        legacy = sealed_bytes is None
        if sealed_bytes is None:
            if signed_only:
                return False
            rec = json.loads(p.with_suffix(".verified.json").read_text())
            if rec.get("signed") is not False:
                return False
            sealed_bytes = p.read_bytes()
            if hashlib.sha256(sealed_bytes).hexdigest() != rec["sha256"]:
                return False
        # Copy the verified bytes to a private wheel pathname. The mutable
        # cache path is never passed to an installer. 0334: into the stable store when there is one (uv / pipx receipts
        # record this path), re-hashed before each command; otherwise, or when the store cannot be written, as before.
        pin = None
        if store:
            try:
                pin = auto_update.pin_artifact(sealed_bytes, frm, store, signed=not legacy)
            except ValueError:
                pin = None
        if pin:
            from . import upgrade_wheels
            for cmd in auto_update.ready_install_commands(info, pin.path):
                cmd = upgrade_wheels.for_rollback(cmd, pin)
                auto_update.check_artifact(pin)
                if run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True).returncode:
                    return False
        else:
            import contextlib
            with contextlib.ExitStack() as stack:
                import tempfile
                scratch = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="agentj-rollback-")))
                scratch.chmod(0o700)
                wheel_copy = scratch / f"agentj-{frm}-py3-none-any.whl"
                with open(wheel_copy, "xb") as dst:
                    dst.write(sealed_bytes)
                wheel_copy.chmod(0o400)
                for cmd in auto_update.ready_install_commands(info, wheel_copy):
                    if run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True).returncode:
                        return False
        v = run(new_argv(info) + ["--version"], stdin=subprocess.DEVNULL, capture_output=True, text=True)
        return not v.returncode and frm in ((v.stdout or "") + " " + (v.stderr or "")).split()
    except Exception as e:  # noqa: BLE001 — a failed rollback is reported, never raised
        _logged(st, "rollback_failed", e)
        return False


RECOVERY_BLOCKED_WHY = (
    "已启用密钥吊销保护，已禁用手动旧包恢复命令；请保留安全记录并向前修复，不要强制安装旧包",
    "Key revocation protection is active; manual cached-package recovery commands are disabled. "
    "Keep the security journals and repair forward; do not force-install the old package",
)


def recover_of(info: dict, wheel, rb: str, *, st=None) -> dict:
    if rb != "failed" or not wheel or wheel == HOST_WHEEL:
        return {}
    from .credential_revoke import require_compatible_version
    if st is None:
        from .state import State
        st = State()
    try:
        # A manual command bypasses the runtime guard; with journals, never suggest one.
        require_compatible_version(st, None)
    except ValueError:
        return {"recovery_blocked": "revocation_downgrade_blocked"}
    try:
        from . import auto_update
        cmds = auto_update.ready_install_commands(info, wheel)   # a hint: offline (fetch defaults off)
    except Exception:  # noqa: BLE001
        return {}
    return {"recover": " && ".join(auto_update.command_line(c) for c in cmds)} if cmds else {}


def take_marker(st, now: float | None = None) -> dict | None:
    """The authorized-upgrade marker, removed as it is read (so the phones hear it once). None when absent, malformed or
    older than 14 days."""
    p = st.root / UPGRADED
    try:
        d = json.loads(p.read_text())
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        d = None
    try:
        p.unlink()
    except OSError:
        return None                                  # cannot remove it: stay quiet rather than repeat on every start
    now = time.time() if now is None else now
    if not (isinstance(d, dict) and isinstance(d.get("to"), str) and parse(d["to"])
            and ("from" not in d or isinstance(d["from"], str) and parse(d["from"]))
            and isinstance(d.get("at"), int) and now - d["at"] <= MARKER_TTL):
        return None
    return d


def web_state(web: str | None, version: str | None = None, timeout: float = 5.0) -> str | None:
    version = version or __version__
    try:
        p = urllib.parse.urlparse(str(web or ""))
        if not (p.scheme == "https" or (p.scheme == "http" and p.hostname in LOOPBACK)) or not parse(version):
            return None
        req = urllib.request.Request(str(web).rstrip("/") + "/version.json", headers={"User-Agent": "agentj/" + __version__,
                                                                                    "Cache-Control": "no-cache"})
        with open_download(req, timeout=timeout) as r:
            served = json.loads(r.read(1 << 20).decode()).get("version")
    except Exception:  # noqa: BLE001 — never keeps the receipt from going out
        return None
    if not isinstance(served, str) or not parse(served):
        return None
    return "same" if parse(served) >= parse(version) else "older"


def web_refresh_text(lang="zh", web: str | None = "older") -> str:
    """The server version is known, not the version loaded in this browser.
    Settings remains usable offline; reloading a page cannot restart its host.
    """
    menu = ('the top-right gear (Settings) → scroll to "Web app" → "Update and reload" (the circular-arrow button below the version on older pages)' if lang == "en" else
            '右上角齿轮（设置）→ 向下找到「网页版 App」→「更新并刷新」（旧页面是版本号下方的圆形箭头按钮）')
    if web == "same":
        note = ('The web server has this version: just refresh the page.' if lang == "en" else
                '网页服务器已上线同一版本：刷新页面即可。')
    elif web is None:
        note = ('Could not check the web server version: refresh the page once.' if lang == "en" else
                '这次没查到网页服务器的版本：刷新一次页面试试。')
    else:
        note = ('The new web page will be released separately; refresh after it is available.' if lang == "en" else
                '手机/网页的新版会单独上线；新版网页稍后上线，再刷新页面。')
    if lang == "en":
        return (note + ' To refresh, tap ' + menu + '. If the page stays grey, close and reopen it. '
                'Use Repair connection below, or Settings → Emergency repair. If the host is offline, wake that computer first.')
    return (note + '刷新入口：' + menu + '。若刷新后仍灰，先关闭并重新打开页面。'
            '使用下方「修复连接」，或前往设置中的「紧急修复」。Agent J 主机离线时，请先唤醒它。')


def repair_upgrade(st, rows):
    """P481: same local root refresh as init, and existing reconnect repair.
    No new keys, no raw output, no action inferred from arbitrary doctor hints.
    Always recheck afterwards; an attempted repair is not evidence of success.
    """
    import contextlib
    import io
    from . import working_root, wizard, preferences, reconnect
    ids = []
    findings = {r.get("id"): r for r in rows if isinstance(r, dict) and r.get("status") in ("warn", "fail")}
    from . import claude_statusline
    if claude_statusline.ensure_default(st):    # P565B: re-chain a status-line tap the new Python left behind (never raises)
        ids.append("shared_statusline")
    if any(k in findings for k in ("work-root", "root-structure")):
        ids.append("root-structure")
        try:
            root = working_root.select(st)
            # Only refresh an existing root; never create/move a customer's folder.
            if root.is_dir():
                working_root.record(st, root)
                lang = preferences.get(preferences.effective(st), "appearance.language", "zh")
                wizard.bootstrap_root(root, lang=lang)
                cfg = st.agent_config() or {}
                kind = cfg.get("kind")
                hs = list(dict.fromkeys(["claude", "codex"] + ([kind] if kind in wizard.HARNESSES else [])))
                wizard.install(root, hs, lang)
                wizard.refresh_root(root, hs, lang, st=st)
        except (OSError, ValueError, wizard.WizardError):
            pass  # the second doctor preserves the unresolved finding
    if resume_handoff(st):
        ids.append("upgrade-handoff")
    if any(k in findings for k in ("serve", "service")):
        ids.append("serve")
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                reconnect.run(st, out=io.StringIO())
        except (OSError, ValueError):
            pass
    return ids


def resume_handoff(st) -> bool:
    """#460: an apply inside the Agent fence (P591: no service manager there) whose host has no upgrade op `service` left
    the host's pending record for this version and no restart job. This doctor runs outside the fence (the host's `health`
    op) and schedules that restart. Never inside the fence, never twice, only onto the version running this code."""
    from . import fence, service, service_recovery
    p = read_pending(st, __version__)
    r = service_recovery.read(st) or {}
    if not p or fence.inside() or r.get("target") == __version__ and r.get("at", 0) >= p.get("at", 0):
        return False
    try:
        if not service.status().get("installed"):
            return False
        service_recovery.schedule(st, service.agentj_argv(), __version__)
    except Exception as e:  # noqa: BLE001 — the doctor rows still say what is wrong
        _logged(st, "upgrade_handoff_failed", e)
        return False
    st.log("upgrade_handoff", status="scheduled")
    return True


def upgrade_due(st):
    """Old updaters invoke plain doctor: recognise only a recent record for this version."""
    for name in (UPGRADED, PENDING):
        try:
            r = json.loads((st.root / name).read_text())
            if isinstance(r, dict) and r.get("to") == __version__ and 0 <= time.time() - r["at"] < 3600:
                return True
        except (OSError, ValueError, TypeError, KeyError):
            pass
    # serve consumes upgraded.json for its phone receipt; the manager's journal survives it.
    from . import service_recovery
    r = service_recovery.read(st) or {}
    return (r.get("target") == __version__ and r.get("status") in ("pending", "running", "waiting", "ok")
            and isinstance(r.get("at"), (int, float)) and 0 <= time.time() - r["at"] < 3600)


def health_text(counts, lang="zh", rows=None, *, verified_upgrade=False) -> str:
    if any(r.get('id') == 'dashboard' and r.get('status') == 'warn' and r.get('server_unavailable') is True
           for r in rows or [] if isinstance(r, dict)) and not upgrade_blockers(rows)[0] and not any(
               r.get('session_disconnected') is True for r in rows or [] if isinstance(r, dict)):
        return ("The server is temporarily unavailable. Account connection could not be verified. "
                "Check again later." if lang == "en" else
                "服务端暂时不可用，本次未能验证账户连接，请稍后再检查。")
    if verified_upgrade:
        blockers, _ = upgrade_blockers(rows)
        if not blockers and any(r.get("session_disconnected") is True for r in rows or [] if isinstance(r, dict)):
            return ("The program is upgraded, but the Claude session is disconnected. Tap Repair; if it remains disconnected, "
                    "tap Ask support on this page." if lang == "en" else
                    "程序已升级，但 Claude 会话没接上。点「一键修复」；若仍未接上，点本页「请客服帮忙」。")
        if not blockers and counts:
            return "Upgrade succeeded; host self-check passed at this time." if lang == "en" else "升级成功，主机本次自检通过。"
        if not counts or blockers == [DOCTOR_UNPARSABLE]:
            return ("The host self-check could not finish. Tap Repair on your phone." if lang == "en" else
                    "主机自检未能完成，点手机上的「一键修复」。")
        # Use exactly the blocking rows, never onboarding reminders or an obsolete count.
        rows = [r for r in rows or [] if r.get("id") in blockers]
        counts = (0, 0, len(blockers))
    if not counts:
        return ("Self-check could not finish. Tap Repair on your phone." if lang == "en" else
                "自检未能完成，点手机上的「一键修复」。")
    if counts[2]:
        # Only known row IDs get user-facing labels; arbitrary detail can contain private data.
        labels = {"version": ("程序版本", "program version"), "python": ("运行环境", "runtime"),
                  "service": ("后台服务", "background service"), "serve": ("后台连接", "host connection"),
                  "relay": ("中继连接", "relay connection"), "main-core": ("Agent 身份", "Agent identity"),
                  "main-config": ("Agent 配置与工作目录", "Agent configuration and working folder"),
                  "main-inject": ("Agent 身份加载", "Agent identity loading"), "state": ("本机数据目录", "local data folder"),
                  "upgrade-restart": ("升级重启", "upgrade restart"), "dashboard": ("账户连接", "account connection"),
                  "platform": ("操作系统", "operating system"), "config": ("程序配置", "configuration"),
                  "agent": ("Agent 设置", "Agent settings"), "agent_cli": ("Agent 程序", "Agent executable"),
                  "alias": ("命令入口", "command shortcuts"), "asr": ("语音识别", "speech recognition"),
                  "auto-update": ("自动升级", "automatic upgrades"), "bound": ("席位绑定", "seat binding"),
                  "codex_perm": ("Codex 权限", "Codex permissions"), "codex_shared": ("Codex 共享会话", "shared Codex session"),
                  "danger": ("Agent 权限设置", "Agent permissions"), "estop": ("暂停状态", "pause state"),
                  "fence": ("Agent 隔离", "Agent isolation"), "friends": ("Agent 好友", "Agent friends"),
                  "hardware": ("Agent J 主机硬件", "computer hardware"), "harness": ("Agent 接入", "Agent connection"),
                  "keep-awake": ("防休眠", "keep-awake"), "linger": ("后台常驻", "background persistence"),
                  "login-session": ("Agent J 主机登录会话", "computer login session"), "migrate": ("本机数据迁移", "local data migration"),
                  "onboard": ("安装初始化", "installation setup"), "passphrase": ("配对口令", "pairing passphrase"),
                  "root-migrate": ("工作目录迁移", "working-folder migration"), "shared_inbound": ("手机消息接入", "phone message delivery"),
                  "skills": ("内置技能", "built-in skills"), "tasks": ("定时任务", "scheduled tasks"),
                  "update": ("升级检查", "upgrade check"), "voice-command": ("语音命令", "voice commands"),
                  "voice-migration": ("语音设置迁移", "voice settings migration"), "voice-model": ("语音模型", "voice model"),
                  "work-root": ("工作目录", "working folder"), "activity": ("操作记录", "activity records")}
        names = [labels[r.get("id")][lang == "en"] for r in rows or []
                 if isinstance(r, dict) and r.get("status") == "fail" and r.get("id") in labels]
        detail = "、".join(dict.fromkeys(names)) if lang != "en" else ", ".join(dict.fromkeys(names))
        why = config_reason_text(config_reason_of(rows), lang)     # 0387: the fixed sentence, never the row's own text
        if lang == "en":
            return f"Self-check found {counts[2]} failed check{'s' if counts[2] != 1 else ''}{': ' + detail if detail else ''}.{' ' + why if why else ''} Tap Repair on your phone."
        return f"自检有 {counts[2]} 项未通过{'：' + detail if detail else ''}。{why}点手机上的「一键修复」。" if why else \
            f"自检有 {counts[2]} 项未通过{'：' + detail if detail else ''}；点手机上的「一键修复」。"
    if lang == "en":
        return f"Self-check passed ({counts[1]} reminder{'s' if counts[1] != 1 else ''}, no failed checks)." if counts[1] else "All self-checks passed."
    return f"自检通过（有 {counts[1]} 项提醒，没有未通过项）。" if counts[1] else "自检全部通过。"


def completion_text(rec, counts, lang="zh", rows=None, web: str | None = "older", machine: str | None = None) -> str:
    """P320: `machine` = the Agent J host's name (several computers each send their own receipt — the owner must tell which);
    `web` = web_state() before the sentence about the page."""
    from .upgrade_diag import previous_version_text, uv_repaired_sentence
    previous = previous_version_text(rec.get("from"), rec["to"], lang)
    if rec.get("uv_repaired") is True and rec.get("result", "ok") == "ok" and counts and counts[2] == 0:
        return uv_repaired_sentence(rec["to"], lang, rec.get("from"))
    if lang == "en":
        where = f'Agent J on the Agent J host "{machine}"' if machine else "Agent J on the Agent J host"
        head = f"{where} has been upgraded to {rec['to']}{previous}."
    else:
        where = f"Agent J 主机「{machine}」上的 Agent J 程序" if machine else "Agent J 主机上的 Agent J 程序"
        head = f"{where}已升级到 {rec['to']}{previous}。"
    return head + " " + health_text(counts, lang, rows, verified_upgrade=True) + "\n\n" + web_refresh_text(lang, web)


def upgraded_text(rec: dict, counts: tuple[int, int, int] | None, lang: str = "zh", rows=None, web: str | None = "older",
                  machine: str | None = None) -> str:
    if rec["to"] == __version__:
        return completion_text(rec, counts, lang, rows, web, machine)
    if lang == "en":
        return f"The upgrade to {rec['to']} did not take effect: the Agent J host still runs {__version__}. " + health_text(counts, lang, rows)
    return f"升级到 {rec['to']} 没有生效：这台Agent J 主机仍运行 {__version__}。" + health_text(counts, lang, rows)


def doctor_counts(rows) -> tuple[int, int, int] | None:
    """(✓, !, ✗) of `agentj doctor` rows, or None."""
    if not isinstance(rows, list):
        return None
    st = [r.get("status") for r in rows if isinstance(r, dict)]
    return st.count("ok"), st.count("warn"), st.count("fail")


# Installation/runtime integrity failures block an upgrade. Owner workflow/config
# findings remain visible but must not turn a verified installation into failure.
UPGRADE_CHECKS = frozenset(("version", "python", "platform", "state", "relay", "dashboard", "service", "serve", "upgrade-restart", "main-core", "main-config", "main-inject"))

# 0387 (ticket NBX1): why the main Agent's settings / work folder check failed, as closed words with one sentence the
# owner can read. The owner's settings file, work folder and files are owner data, never part of the installed package:
# the doctor files those faults under rows that do not block (main-config warn, work-root), so a verified install is not
# reported as failed for something the previous version saw the same way. Only the first two still block.
MAIN_CONFIG_REASONS = {
    "host_state_unreadable": ("Agent J 自己的主机配置文件损坏，读不出来。",
                              "Agent J's own host configuration file is damaged and cannot be read."),
    "identity_unbuildable": ("这个版本没能为当前设置生成主 Agent 的身份说明。",
                             "This version could not build the main Agent's identity for the current settings."),
    "settings_invalid": ("设置文件里有一项写法这个版本不认；升级没有改动你的设置。",
                         "One entry in your settings file is not accepted by this version; the upgrade did not change your settings."),
    "settings_unreadable": ("设置文件读不出来（没有权限）。", "Your settings file cannot be read (permission denied)."),
    "root_unreadable": ("工作文件夹读不了（没有权限，或被 macOS 隐私保护拦住），主 Agent 在里面没法干活。",
                        "The work folder cannot be read (permission denied, or blocked by macOS privacy protection), so the main Agent cannot work in it."),
}


def config_reason_of(rows) -> str | None:
    """The first failed `main-config` row's closed reason, or None."""
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict) and r.get("id") == "main-config" and r.get("status") == "fail":
            return r.get("config_reason") if r.get("config_reason") in MAIN_CONFIG_REASONS else None
    return None


def config_reason_text(reason, lang="zh") -> str:
    pair = MAIN_CONFIG_REASONS.get(reason) if isinstance(reason, str) else None
    return pair[lang == "en"] if pair else ""


def upgrade_health(rows):
    blockers, existing = upgrade_blockers(rows)
    return bool(blockers), existing


# P393 (#121): fixed ids the automatic report may carry — never a summary, hint, path or stderr.
CHECK_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
DOCTOR_UNPARSABLE = "doctor_unparsable"     # the doctor's output was not the {"checks": [...]} it promises
DOCTOR_UNNAMED = "unnamed_check"            # a failed row without a usable id
# The main Agent has not been asked anything since the service restarted (or must refresh its identity): that is the
# expected state right after every upgrade, never a reason to roll back — even from a doctor that marks it ✗.
_WAITING = ("no verified main Agent launch", "restart main Agent: identity metadata differs", "服务重启后还没收到手机消息",
            "升级后从手机发一句话")


def benign_waiting(row) -> bool:
    return (isinstance(row, dict) and row.get("id") == "main-inject"
            and any(str(row.get(k) or "").startswith(_WAITING) for k in ("summary", "detail")))


def upgrade_blockers(rows):
    """→ (blocking check ids, existing non-upgrade failures). An empty first list means the self-check passed. Output that
    is not a list of ok/warn/fail rows is DOCTOR_UNPARSABLE; an unknown/unnamed failed row is not safe to dismiss."""
    if not isinstance(rows, list) or not rows or any(not isinstance(r, dict) or r.get("status") not in ("ok", "warn", "fail") for r in rows):
        return [DOCTOR_UNPARSABLE], []
    failures = [r for r in rows if r["status"] == "fail" and not benign_waiting(r)]
    blockers = []
    for r in failures:
        cid = r.get("id")
        if not cid or not isinstance(cid, str):
            cid = DOCTOR_UNNAMED
        elif cid not in UPGRADE_CHECKS:
            continue
        if cid not in blockers:
            blockers.append(cid)
    return blockers, [r["id"] for r in failures if isinstance(r.get("id"), str) and r["id"] and r["id"] not in UPGRADE_CHECKS]


def check_ids(ids) -> list:
    """The ids a report may carry: fixed-shape, at most ten, no duplicates."""
    out = []
    for i in ids if isinstance(ids, (list, tuple)) else []:
        if isinstance(i, str) and CHECK_ID_RE.fullmatch(i) and i not in out:
            out.append(i)
    return out[:10]


# result block reasons: (exit code, 中文, English)
AUTH_REASONS = {
    "market_managed": (2, market_text(), market_text("en")),
    "bad_code": (2, "授权码格式不对（应为 AJUP- 加 4 组、每组 5 个字符）。把升级邮件整封交给 `--from-email`，不要手抄",
                 "the authorization code is malformed (AJUP- and 4 groups of 5 characters); pass the whole upgrade email to --from-email instead of retyping it"),
    "no_code": (2, "邮件里没有找到授权码（AJUP-…）", "no authorization code (AJUP-…) found in the email"),
    "ambiguous_code": (2, "邮件里有两个不同的授权码：请主人只转发一封升级邮件", "the email holds two different authorization codes: forward one upgrade email only"),
    "ambiguous_version": (2, "邮件里有两个不同的目标版本：请主人只转发一封升级邮件", "the email names two different target versions: forward one upgrade email only"),
    "bad_version": (2, "目标版本号看不懂", "the target version is not a version number"),
    "version_conflict": (2, "--version 和邮件里的目标版本不一致", "--version differs from the email's target version"),
    "bad_email": (2, "读不了邮件文件（不存在或超过 256 KB）", "cannot read the email file (missing or larger than 256 KB)"),
    "read_only": (2, "程序目录是只读的。请按升级修复说明检查主机安装，保留现有配对。",
                  "The program directory is read-only. Follow the host repair guide to inspect the install and keep your existing pairings."),
    "fenced_read_only": (2, "隔离会话的安装目录只读，升级尚未开始。请在已配对的 Agent J 遥控器聊天框发送 /update，出现确认卡时点「现在升级」。",
                         "The isolated session has a read-only install directory. The upgrade has not started. Send /update "
                         "in the chat on your paired Agent J remote. If prompted, tap Upgrade now."),
    # #475: another account (usually root) owns the program files; `fix:` is the one agentj sudo line (phone card)
    "not_owner": (2, "程序目录属于另一个账号（多半是 root，以前用 sudo 装过），这个账号改不了它，什么都没动。运行 fix 那一行（手机弹一张管理员密码卡），再升级",
                  "the program folder belongs to another account (usually root, from an earlier sudo install), so this account "
                  "cannot replace it; nothing was changed. Run the fix line (one administrator card on the phone), then upgrade again"),
    "not_initialised": (2, "这台Agent J 主机还没有 Agent J 身份（agentj init）", "the Agent J host has no Agent J identity yet (agentj init)"),
    "not_linked": (2, "这台Agent J 主机没有加到 Agent J 账号，授权码验证不了。先 `agentj login`（主人在场），或由 Agent 运行 `agentj update apply`",
                   "the Agent J host is not added to an Agent J account, so the code cannot be checked: `agentj login` first (with your human), "
                   "or the Agent runs `agentj update apply`"),
    "unknown": (1, "查不到最新版本（网络不通或 GitHub 连不上），没有升级，授权码也没有用掉。稍后再运行同一条命令",
                "could not find out the latest version (offline or GitHub unreachable); nothing was installed and the code was not used. Run the same command again later"),
    "not_newer": (2, "这台Agent J 主机已经不比公开仓库里的最新版旧，没有可升级的", "the Agent J host is not older than the newest public release; nothing to upgrade"),
    "doctor_failed": (1, "升级后自检失败，Agent 查看 doctor 结果并修复", "post-upgrade doctor failed; inspect and repair"),
    "self_check_failed": (1, "升级后命令无法运行，Agent 先诊断并修复", "post-upgrade command could not run; diagnose and repair"),
    "not_latest": (2, "邮件授权的版本不是公开仓库里的最新发布版，没有升级，授权码没有用掉。请主人确认邮件是不是最新的一封",
                   "the authorized version is not the newest public release; nothing installed, the code was not used. Ask your human whether this is the newest upgrade email"),
    "invalid_authorization": (3, "授权码无效：不存在、不属于这台Agent J 主机所在的账号，或这台Agent J 主机没有绑定。不要再试别的码；请主人确认",
                              "invalid authorization: unknown, from another account, or the Agent J host is not bound. Do not try other codes; ask your human"),
    "not_bound": (3, "这台Agent J 主机在 Agent J 账号里已不是绑定状态", "the Agent J host is no longer bound in the Agent J account"),
    "version_mismatch": (4, "这个授权码是给另一个版本的", "this authorization code is for another version"),
    "expired": (5, "授权码已过期（14 天）。请主人等下一封升级邮件，或自己在终端运行 `agentj update apply`",
                "the authorization code expired (14 days); wait for the next upgrade email, or the Agent runs `agentj update apply`"),
    "already_used": (6, "这台Agent J 主机已经用过这个授权码", "the Agent J host already used this authorization code"),
    "rate_limited": (7, "试得太频繁，一小时后再试", "too many tries; try again in an hour"),
    "unsupported": (8, "Agent J 服务器还不支持升级授权（服务器比这台Agent J 主机的 agentj 旧），没有升级，授权码没有用掉。稍后再运行同一条命令，"
                       "或由 Agent 运行 `agentj update apply`",
                    "the Agent J server does not support upgrade authorization yet (it is older than this agentj); nothing installed, "
                    "the code was not used. Run the same command again later, or the Agent runs `agentj update apply`"),
    "unreachable": (1, "连不上 Agent J 服务器，没有升级，授权码没有用掉。稍后再运行同一条命令",
                    "could not reach the Agent J server; nothing installed, the code was not used. Run the same command again later"),
    "fail": (1, "服务器的回答不对，没有升级", "unexpected answer from the server; nothing installed"),
    "install_failed": (1, "升级命令失败。授权已经记在这台Agent J 主机上：网络恢复后再运行同一条命令即可继续",
                       "the upgrade command failed. The authorization is recorded on the Agent J host: run the same command again to retry"),
    "not_upgraded": (1, "命令跑完了，但程序版本没有变成目标版本", "the commands ran but the program is not at the target version"),
    "already_current": (0, "已经是目标版本，不用再升级", "already at the target version; nothing to do"),
    # P63: a formal failure (apply() used to hit KeyError here and print a traceback instead of UPGRADE_RESULT)
    # P203: a restart now would interrupt something — nothing was installed; the owner decides
    "confirm_on_phone": (10, "现在升级会打断上面列出的事：手机上出了一张升级确认卡，主人点「现在升级」后Agent J 主机自己升级并回报。不要再运行这条命令，"
                             "也不要加 --yes 绕过（除非主人明确说不管这些、直接升级）",
                         "upgrading now would interrupt the items above: an upgrade confirmation card is on the phone; when your human taps "
                         "Upgrade now the Agent J host upgrades and reports. Do not run this command again or bypass it with --yes (unless your "
                         "human explicitly says to upgrade anyway)"),
    "upgrade_card_ready": (10, "请点手机卡片上的「现在升级」，主机会安装所选版本并把结果发回对话。",
                           "Tap Upgrade now on the phone card. The host will install the selected version and report here."),
    "not_confirmed": (10, "没有确认，没有升级", "not confirmed; nothing was installed"),
    # R-0060 (upgrade_friend.py): a friend — a Same owner device too — asked; never upgraded on the friend's authority
    "host_unverified": (10, "Agent 运行的升级要先经主机核实是谁要求的；现在核实不了（主机没回答或连不上），什么都没装。请主人在遥控器发 /update，"
                            "或在这台 Agent J 主机的终端里自己运行 `agentj update apply`。不要重跑、不要换别的办法",
                        "an upgrade run by the Agent must first be checked with the host (who asked for it); the host could "
                        "not be reached or did not answer, so nothing was installed. Your human sends /update in the remote, "
                        "or runs `agentj update apply` in this computer's terminal. Do not retry or try another way"),
    "friend_request": (10, "这次升级是好友（含同主人的其他设备）请求的，不按好友授权升级，什么都没装。主人的遥控器上已出升级确认卡，主人点「现在升级」"
                           "或在遥控器发 /update 才会升级。不要再运行这条命令，也不要加 --yes",
                       "a friend (a Same owner device too) asked for this upgrade; a friend never authorises it, nothing was "
                       "installed. An upgrade card is on your human's remote: it upgrades only when they tap Upgrade now or "
                       "send /update. Do not run this command again or add --yes"),
    # 0313 (ADR-0313-update-in-session): an Agent's apply inside the hosted session runs as the host's /update job
    "handed_to_host": (0, "升级已交给主机在会话外执行（不在本会话里安装，也不在本会话里重启）。本轮说一句就结束，不要等待、不要重跑："
                          "主机等本轮结束、空闲后安装并重启，完成后把结果发回本会话（旧版本 → 新版本和自检结论）",
                       "the host runs the upgrade outside this session (nothing installs or restarts in this session). End this "
                       "turn with one sentence; do not wait or retry: the host installs and restarts once idle, then sends the "
                       "result (old → new version and the self-check) back to this session as a new message"),
    "upgrade_in_progress": (10, "主机上已经有一次升级在进行，这次没有再发起；不要重跑，结果由主机回报",
                            "an upgrade is already running on the host; nothing new was started. Do not retry: the host reports the result"),
    "service_failed": (1, "程序已升级，但服务没能重新安装：运行 `agentj service install`",
                       "upgraded, but service recovery failed: run `agentj service start`"),
    # P277: the failed step, finer (install_failed / artifact_refused / service_failed above stay for older records)
    "download_failed": (1, "下载正式发布包失败（网络不通或 agentj.app 暂时连不上），什么都没安装。稍后再运行同一条命令",
                        "downloading the published release failed (offline or agentj.app unreachable); nothing was installed. "
                        "Run the same command again later"),
    "signature_or_hash_mismatch": (1, "下载到的发布包签名或哈希校验不对，拒绝安装，什么都没装。不要绕过校验；稍后重试，仍失败就交给客服",
                                   "the downloaded release failed its signature/hash check and was refused; nothing was installed. "
                                   "Never bypass the check; retry later, and leave it to support if it keeps failing"),
    "install_artifact_unavailable": (1, "Agent J 的私有安装包目录写不进去（磁盘满、配额或权限），什么都没装。腾出空间或修好权限后再运行同一条命令",
                                     "Agent J's private install-artifact folder could not be written (disk full, quota or "
                                     "permissions); nothing was installed. Free space or fix permissions, then run the same command again"),
    "install_artifact_changed": (1, "已校验的安装包在安装前被改动、替换或缺了签名记录，已停止安装、不再重试；如果之前已有安装尝试，rollback 行说明是否回滚。"
                                    "不要绕过校验；先运行 agentj doctor，再运行同一条命令",
                                 "the verified package was changed, replaced or lost its signature record before installing, so "
                                 "installation stopped with no retry; if an install attempt had already run, the rollback line says "
                                 "whether it was rolled back. Never bypass the check; run agentj doctor, then the same command again"),
    "uv_failed": (1, "安装命令失败，原文见 stderr 行；已尝试回滚到原版本（见 rollback 行）。修好原因后再运行同一条命令",
                  "the install command failed (its own words are on the stderr lines); a rollback to the previous version was "
                  "tried (see rollback). Fix the cause, then run the same command again"),
    "service_restart_failed": (1, "新版已装好，但后台服务没能重启接管；已尝试回滚。运行 `agentj doctor`，再按提示 `agentj service start`",
                               "the new version installed but the background service did not restart; a rollback was tried. "
                               "Run `agentj doctor`, then `agentj service start` as it says"),
    "unsupported_install": (1, "这台Agent J 主机的安装方式（源码目录或旧名安装）不能自动升级，什么都没装；按 install.md 重新安装",
                            "this installation (a source checkout or the old package name) cannot be upgraded automatically; "
                            "nothing was installed — reinstall as install.md says"),
}


def _exit_of(reason: str) -> int:
    """Exit code of a result reason; one not in AUTH_REASONS is a plain failure (1), never a KeyError."""
    return AUTH_REASONS.get(reason, (1,))[0]


def _diagnostic_runner(run, out):
    """Keep original exception metadata before a command wrapper discards it."""
    def measured(*args, **kw):
        try:
            return run(*args, **kw)
        except (OSError, subprocess.SubprocessError) as exc:
            from .upgrade_diag import exception_evidence
            if "exception_type" not in out:
                out.update(exception_evidence(exc, out.get("step")))
            raise
    return measured


def authorized_apply(st, code: str | None, target: str | None, **kw) -> dict:
    """Contract C3 (see _authorized_apply). P277: an attempt that got as far as the download is remembered (last upgrade)."""
    if market_managed() or market_managed(kw.get("prefix")):
        return market_result()
    from . import upgrade_diag
    res = owner_check(_authorized_apply(st, code, target, **kw), kw.get("prefix"))
    if res.get("reason") == "upgraded" and res.get("service") == "not_installed" and kw.get("plan_fn") is None:
        from .auto_update import prune_upgrade_downloads
        prune_upgrade_downloads(st, res["to"], res["from"])
    upgrade_diag.remember(st, res)
    return res


def owner_check(res: dict, prefix=None) -> dict:
    """#475: a refusal for an unwritable program folder, or an installer's permission error, names the other account that
    owns the files and the one fix line (agentj sudo → an administrator card on the phone). Never raises."""
    if not isinstance(res, dict):
        return res
    denied = res.get("reason") == "uv_failed" and any(n in str(res.get("stderr_tail") or "").lower()
                                                     for n in ("permission denied", "os error 13", "operation not permitted"))
    if res.get("reason") not in ("read_only", "permission_denied", "not_owner") and not denied:
        return res
    try:
        from .upgrade_owner import blocked
        own = blocked(prefix)
    except Exception:  # noqa: BLE001 — the original result stands
        own = None
    if own:
        res.update(owner_kind=own["owner_kind"], fix=own["fix"])
        if res["reason"] == "read_only":
            res.update(reason="not_owner", exit=_exit_of("not_owner"))
    return res


def _authorized_apply(st, code: str | None, target: str | None, *, mail: dict | None = None, prefix: str | None = None,
                      check_fn=None, auth_fn=None, run=None, svc_on=None, say=None, plan_fn=None, rollback_fn=None) -> dict:
    if market_managed() or market_managed(prefix):
        return market_result()
    from . import cloud
    check_fn = check_fn or check
    auth_fn = auth_fn or cloud.upgrade_auth
    run = run or subprocess.run
    say = say or (lambda line: None)
    out = {"from": __version__, "to": target, "service": "unchanged"}
    original_run = run
    run = _diagnostic_runner(run, out)

    def done(reason: str, result: str | None = None, **kw) -> dict:
        ex = _exit_of(reason)
        return {**out, **kw, "result": result or ("ok" if ex == 0 else "failed" if ex == 1 else "refused"), "reason": reason,
                "exit": ex}
    if mail is not None:
        if mail.get("problem"):
            return done(mail["problem"])
        code = mail["code"]
        if target and mail.get("version") and mail["version"] != target:
            return done("version_conflict")
        target = target or mail.get("version")
        out["to"] = target
    code = normalise_code(code)
    if not code:
        return done("bad_code")
    if target is not None and parse(target) is None:
        return done("bad_version")
    if not writable(prefix):
        return done("read_only")
    if not st.exists():
        return done("not_initialised")
    if cloud.read_cloud(st) is None:
        return done("not_linked")
    r = check_fn()
    target = target or r.get("latest")
    out["to"] = target
    if r["status"] == "unknown":
        return done("unknown", latest=None)
    if target and compare(__version__, target) == 0:
        return done("already_current")
    if r["status"] != "newer":
        return done("not_newer", latest=r.get("latest"))
    if r["latest"] != target:
        return done("not_latest", latest=r["latest"])
    a = auth_fn(st, code, target)
    if a["status"] == "already_used" and _spent_here(st, code, target):
        say("· 这台Agent J 主机之前已用这个授权码授权过这个版本，继续安装 / the Agent J host already holds this authorization; installing")
    elif a["status"] != "ok":
        reason = a["status"] if a["status"] in AUTH_REASONS else "fail"
        return done(reason, **({"granted": a["version"]} if a.get("version") else {}))
    else:
        st.write_private(st.root / AUTH_REC, json.dumps({"version": target, "code_sha256": _code_hash(code),
                                                          "at": int(time.time())}).encode())
        st.log("upgrade_authorized", status=target)
    info = install_kind(prefix)
    from .upgrade_diag import plan_detail, plan_fields, plan_reason, run_step
    out["step"] = "download"
    try:
        plan = (plan_fn or verified_plan)(st, info, target)
    except Exception as e:  # noqa: BLE001 — P277: download vs signature/hash, the exception type kept (never its text)
        from .upgrade_diag import exception_evidence
        if isinstance(e, ValueError) and str(e) == 'not_owner':
            return done('not_owner')
        return done(plan_reason(e), detail=plan_detail(e), **plan_fields(e), **exception_evidence(e, "download"))
    _pre_snapshot(st)
    # P192 (B15): the same cached-wheel rollback as `apply` — this path used to leave a half-installed version behind
    old = (rollback_fn or rollback_wheel)(st)
    def back(reason, **kw):
        ok = roll_back(st, info, old, __version__, original_run)
        rb = "ok" if ok else "failed" if old else "unavailable"
        st.log("upgrade_rollback", status=rb, reason=reason)
        return done(reason, rollback=rb, **recover_of(info, old, rb, st=st), **kw)
    out["step"] = "install"
    from .auto_update import command_line
    for c in plan:
        if c[0]:
            say("$ " + command_line(c))
        rc, tl, dep = install_step(_pinned(run), c, say, out, target, artifact_store(st),   # 0334: network-class retries
                                   sealed=plan_fn is None)
        if rc != 0:
            st.log("upgrade_failed", status=str(rc))
            if dep.pop("_untouched", False):          # nothing ran: no rollback needed
                return done(dep.pop("reason"), phase="prepared", **dep)
            return back(dep.pop("reason", "uv_failed"), **({"stderr_tail": tl} if tl else {}), **dep)
    argv = new_argv(info)
    out["step"] = "verify"
    try:
        v = run(argv + ["--version"], stdin=subprocess.DEVNULL, capture_output=True, text=True)
        now_v = ((v.stdout or "") + " " + (v.stderr or "")).split()
    except OSError as e:
        v, now_v = e, []
    if target not in now_v:
        st.log("upgrade_failed", status="version")
        return back("not_upgraded", **version_diag(v, target, __version__, info))
    st.log("upgrade_done", status=target)
    from .auto_update import prune_artifacts
    if artifact_store(st):
        prune_artifacts(artifact_store(st), (target, __version__))     # 0334: installed — keep the current + previous
    if svc_on is None:
        from . import service
        try:
            svc_on = bool(service.status().get("installed") or service.legacy_status().get("installed"))
        except Exception as e:  # noqa: BLE001 — an installed service whose manager cannot be read must fail closed
            return done("service_status_failed", service_error=type(e).__name__)
    if not svc_on:
        write_marker(st, __version__, target, uv_repaired=out.get("uv_repaired", False))
        return {**out, "result": "ok", "reason": "upgraded", "service": "not_installed", "exit": 0}
    write_pending(st, __version__, target, info, old)    # P142: the recovery worker writes the marker right before restart
    #                                                       (P192: and has the old wheel to roll back to, as after `apply`)
    out["step"] = "service"
    say(f"✓ 已安装 {target}。服务将在当前任务结束后重启，重启成功后会通知手机。 / Installed {target}. "
        "The service will restart when idle and notify the phone once the restart is confirmed.")
    rc, tl = run_step(run, argv + ["service", "install", "--deferred", target], say)
    if rc == NO_MANAGER_EXIT:      # P278: no systemd here — the new version stays (a rollback could not restart either)
        (st.root / PENDING).unlink(missing_ok=True)
        write_marker(st, __version__, target, uv_repaired=out.get("uv_repaired", False))
        return done("service_restart_failed", **no_manager(tl))
    if rc != 0:
        return back("service_restart_failed", service="failed", stderr_tail=tl)
    return {**out, "result": "ok", "reason": "upgraded", "service": "restart_scheduled", "exit": 0}


# P205 / R-0060 (ARCHITECTURE): inside the fence the state directory is an empty mount, so the host does the cached
# wheel, pending record, rollback and health over elevate.sock `{"t": "upgrade", "op": …}` (host_op below). An older serve
# answers `refused`: the fenced apply still installs and returns `unverifiable_in_fence`.
HOST_WHEEL = "host"          # apply's `old` when the host holds the cached old wheel (fenced path)
HEALTH_TIMEOUT = 300


def _host(st, op: str, timeout: float = 60, **kw) -> dict | None:
    """One upgrade op on the host over elevate.sock; None when the host cannot do it (no serve, an older serve, an error)."""
    try:
        from .elevate import client_request
        res = client_request(st, {"t": "upgrade", "op": op, **kw}, timeout)
    except Exception as e:  # noqa: BLE001 — the channel is optional; the fenced apply reports what it could not do
        _logged(st, "upgrade_host_failed", e)
        return None
    # The card request has a closed refusal vocabulary the caller needs for its
    # next step. Other upgrade operations keep their successful-result contract.
    if isinstance(res, dict) and (res.get("ok") is True or op == "phone_offer" and res.get("ok") is False):
        return res
    return None


def host_channel(st) -> bool:
    """The host answers upgrade ops and runs this very version (from = the host's version, its wheel is the rollback)."""
    r = _host(st, "ping", 10)
    return bool(r) and r.get("version") == __version__


def _pre_snapshot(st) -> None:
    """P207: the owner's files (friends, card, remote names, address book, theme, preferences) are copied before anything
    is installed; a failure here never blocks the upgrade (serve's start snapshot and self-heal are the second net)."""
    try:
        from . import userdata
        userdata.snapshot(st, "pre-upgrade-v" + __version__)
    except Exception:  # noqa: BLE001
        pass


def apply(st, target=None, *, fenced=None, **kw):
    """Explicit caller-requested upgrade (see _apply). P277: an attempt that got as far as the download is remembered as the
    last upgrade — in the state directory, or inside the fence by the host (elevate.sock op `record`)."""
    if market_managed() or market_managed(kw.get("prefix")):
        return market_result()
    from . import upgrade_diag
    if fenced is None:
        from . import fence
        fenced = fence.inside()
    res = owner_check(_apply(st, target, fenced=fenced, **kw), kw.get("prefix"))
    if (not fenced and res.get("reason") == "upgraded" and res.get("service") == "not_installed"
            and kw.get("plan_fn") is None):
        from .auto_update import prune_upgrade_downloads
        prune_upgrade_downloads(st, res["to"], res["from"])
    upgrade_diag.remember(st, res, fenced=fenced)
    return res


def _apply(st, target=None, *, prefix=None, check_fn=None, run=None, say=None, svc_on=None, plan_fn=None, rollback_fn=None,
           fenced=None, lease_end=None, start_allowed=None):
    if market_managed() or market_managed(prefix):
        return market_result()
    run, say = run or subprocess.run, say or (lambda line: None)
    if fenced is None:
        from . import fence
        fenced = fence.inside()
    r = (check_fn or check)()
    target = target or r.get("latest")
    out = {"from": __version__, "to": target, "service": "unchanged"}
    original_run = run
    run = _diagnostic_runner(run, out)
    def done(reason, result=None, **kw):
        ex = _exit_of(reason)
        return {**out, **kw, "result": result or ("ok" if ex == 0 else "failed" if ex == 1 else "refused"),
                "reason": reason, "exit": ex}
    if target is not None and parse(target) is None:
        return done("bad_version")
    if r["status"] == "unknown":
        return done("unknown")
    if r["status"] != "newer":
        return done("already_current" if r["status"] == "current" else "not_newer")
    if target != r.get("latest"):
        return done("not_latest")
    if not writable(prefix):
        if fenced:
            offer = _host(st, "phone_offer", 10, version=target)
            if offer and offer.get("card") in ("new", "reused"):
                return done("upgrade_card_ready", offer_state=offer["card"])
            why = offer.get("why") if offer else "no_host"
            if why == "market_managed":
                return market_result()
            return done("fenced_read_only", offer_state=why if why in PHONE_OFFER_STATES else "unavailable")
        return done("read_only")
    info = install_kind(prefix)
    if svc_on is None:
        from . import service
        try:
            svc_on = bool(service.status().get("installed") or service.legacy_status().get("installed"))
        except Exception as e:  # noqa: BLE001 — an installed service whose manager cannot be read must fail closed
            return done("service_status_failed", service_error=type(e).__name__)
    from .upgrade_diag import plan_detail, plan_fields, plan_reason, run_step
    out["step"] = "download"
    try:
        plan = (plan_fn or verified_plan)(st, info, target)
    except Exception as e:  # noqa: BLE001 — P277: download vs signature/hash, the exception type kept (never its text)
        from .upgrade_diag import exception_evidence
        if isinstance(e, ValueError) and str(e) == 'not_owner':
            return done('not_owner')
        return done(plan_reason(e), detail=plan_detail(e), **plan_fields(e), **exception_evidence(e, "download"))
    if not fenced:
        _pre_snapshot(st)          # P207 (inside the fence the state directory is an empty mount; serve snapshots at start)
    chan = fenced and host_channel(st)
    if fenced:
        out["health"] = "host" if chan else "unverifiable"
        prep = _host(st, "prepare", 600, to=target) if chan else None
        old = HOST_WHEEL if prep and prep.get("rollback") else None
    else:
        old = (rollback_fn or rollback_wheel)(st) if st.exists() else None
    def back(reason, **kw):
        if fenced:
            res = _host(st, "rollback", 900, to=target) if chan else None
            rb = res["rollback"] if res and res.get("rollback") in ("ok", "failed", "unavailable") else (
                "failed" if old else "unavailable")
            return done(reason, rollback=rb, **kw)
        ok = roll_back(st, info, old, __version__, original_run) if st.exists() else False
        rb = "ok" if ok else "failed" if old else "unavailable"
        if st.exists():
            st.log("upgrade_rollback", status=rb, reason=reason)
        return done(reason, rollback=rb, **recover_of(info, old, rb, st=st), **kw)
    out["step"] = "install"
    from .auto_update import command_line
    for index, cmd in enumerate(plan):
        if cmd[0]:
            say("$ " + command_line(cmd))
        rc, tl, dep = install_step(_pinned(run), cmd, say, out, target, artifact_store(st, fenced),   # 0334: retries
                                   sealed=plan_fn is None, lease_end=lease_end, start_allowed=start_allowed)
        if rc:
            if not fenced and st.exists():
                st.log("upgrade_failed", status=str(rc))
            if dep.pop("_untouched", False) and index == 0:
                return done(dep.pop("reason"), phase="prepared", **dep)
            return back(dep.pop("reason", "uv_failed"), **({"stderr_tail": tl} if tl else {}), **dep)
    out["step"] = "verify"
    argv = new_argv(info)
    handed = False      # P192 (B15): until the service hand-off / marker, any failure rolls back (an OSError included)

    def record(kind: str) -> None:
        """pending (with a service) or marker (without): in the state directory, or by the host when fenced (P205)."""
        if fenced:
            if not (chan and _host(st, kind, 30, to=target)):
                out["handoff"] = "not_recorded"
        elif st.exists():
            if kind == "pending":
                write_pending(st, __version__, target, info, old)
            else:
                write_marker(st, __version__, target, uv_repaired=out.get("uv_repaired", False))
    try:
        v = run(argv + ["--version"], stdin=subprocess.DEVNULL, capture_output=True, text=True)
        if v.returncode or target not in ((v.stdout or "") + " " + (v.stderr or "")).split():
            return back("not_upgraded", **version_diag(v, target, __version__, info))
        from .auto_update import prune_artifacts
        if artifact_store(st, fenced):
            prune_artifacts(artifact_store(st, fenced), (target, __version__))  # 0334: installed — keep current + previous
        if svc_on:
            record("pending")
            out["step"] = "service"
            # The new CLI hands off before touching the calling service tree.
            rc, tl = run_step(run, argv + ["service", "install", "--deferred", target], say, catch=False)
            if rc == NO_MANAGER_EXIT:   # P278: no systemd — keep the new version, the marker instead of the pending record
                if not fenced and st.exists():
                    (st.root / PENDING).unlink(missing_ok=True)
                record("marker")
                return done("service_restart_failed", **no_manager(tl))
            if rc:
                return back("service_restart_failed", service="failed", stderr_tail=tl)
            out["service"] = "restart_scheduled"
        else:
            record("marker")
            out["service"] = "not_installed"
        handed = True
        out["step"] = "health"
        from . import auto_update
        for attempt in range(auto_update.SELF_CHECK_TRIES):
            rows = None
            if fenced:
                out["health"] = "host" if chan else "unverifiable"     # each look starts from what the fence can see
            if chan:
                h = _host(st, "health", HEALTH_TIMEOUT + 30)
                rows = h.get("checks") if h and isinstance(h.get("checks"), list) else None
                if rows is None:
                    out["health"] = "unverifiable"
            if rows is not None:
                blockers, existing = upgrade_blockers(rows)
            else:
                health = run(argv + ["doctor", "--json"], stdin=subprocess.DEVNULL, capture_output=True, text=True)
                try:
                    rows = json.loads(health.stdout)["checks"]
                    blockers, existing = upgrade_blockers(rows)
                except (ValueError, TypeError, KeyError, AttributeError):
                    blockers, existing = ([DOCTOR_UNPARSABLE] if health.returncode else []), []
                if fenced and blockers == [DOCTOR_UNPARSABLE]:
                    # ADR-0269-fenced-doctor: the version is already verified; a fenced doctor that could not even produce its
                    # document (an older doctor crashing on host-only files the fence hides, EPERM on macOS) proves nothing
                    # about the host — "unverifiable in fence", never "the upgrade failed". The id stays among pending_checks.
                    out["health"], blockers, rows = "unverifiable", [], [{"id": DOCTOR_UNPARSABLE, "status": "warn"}]
            # R-0045: the nightly worker's P393 rule on this path too — a service / serve row that has not settled yet is
            # looked at again (SELF_CHECK_TRIES, SELF_CHECK_WAIT apart); any other blocker fails at once.
            if not blockers or not set(blockers) <= auto_update.TRANSIENT_CHECKS or attempt == auto_update.SELF_CHECK_TRIES - 1:
                break
            time.sleep(auto_update.SELF_CHECK_WAIT)
        out["existing_issues"] = existing
        out["pending_count"] = sum(r.get("status") != "ok" for r in rows or [] if isinstance(r, dict))
        out["pending_checks"] = check_ids([r.get("id") for r in rows or [] if isinstance(r, dict) and r.get("status") != "ok"])
        if blockers:
            from .upgrade_diag import service_reason_of
            # 0373: installed, verified, service active, API reachable; only relay_reason `unreachable` is forgiven
            if svc_on and blockers == ["relay"] and [r.get("relay_reason") for r in rows if r.get("id") == "relay"] == ["unreachable"] \
                    and any(r.get("id") == "service" and r.get("status") == "ok" and not r.get("unverifiable") for r in rows):
                return {**out, "result": "ok", "reason": "upgraded_relay_pending", "exit": 0}
            why = service_reason_of(rows) if "service" in blockers else None     # R-0045: a closed word, never the summary
            config_why = config_reason_of(rows) if "main-config" in blockers else None    # 0387: closed word, local only
            return {**out, "result": "failed", "reason": "doctor_failed", "failed_checks": check_ids(blockers),
                    **({"service_reason": why} if why else {}), **({"config_reason": config_why} if config_why else {}), "exit": 1}
    except OSError:
        if not handed:
            return back("self_check_failed", **({"service": "failed"} if svc_on else {}))
        return {**out, "result": "failed", "reason": "self_check_failed", "exit": 1}
    if out.get("health") == "unverifiable":
        return {**out, "result": "ok", "reason": "unverifiable_in_fence", "exit": 0}
    return {**out, "result": "ok", "reason": "upgraded", "exit": 0}



def repair_install(st, *, target=None, runner=None, service_installed=None, plan_fn=None, info=None):
    """Explicit same-version repair; signed published wheel, never a Git checkout.

    The service is rebuilt only if previously installed; the state directory is untouched.
    """
    from . import auto_update, service, upgrade_wheels
    runner = runner or subprocess.run
    target = target or __version__
    result = {"from": __version__, "to": target, "service": "unchanged"}
    def finish(reason, **extra):
        return {**result, **extra, "reason": reason, "result": "ok" if reason == "reinstalled" else "failed",
                "exit": 0 if reason == "reinstalled" else 1}
    if market_managed():
        return market_result()
    if parse(target) is None or target != __version__:
        return finish("unsupported_install")
    info = info or install_kind()
    if info.get("kind") == "checkout" or info.get("legacy") or not writable(info.get("where")):
        return finish("unsupported_install")
    if service_installed is None:
        try:
            service_installed = bool(service.status().get("installed") or service.legacy_status().get("installed"))
        except Exception:
            service_installed = False
    try:
        import contextlib
        import tempfile
        from .state import State
        with contextlib.ExitStack() as stack:
            pinned = None
            preparation = None
            if plan_fn is not None:  # injected isolated tests; production always seals the published bytes
                plan = plan_fn(st, info, target)
            else:
                require_native_install(info)
                wheel = verified_wheel(target)  # fetch/hash/signature/identity before any install
                sealed_bytes = auto_update.signed_cached_bytes(State(wheel.parent.parent), target)
                if sealed_bytes is None:
                    return finish("artifact_signature_mismatch")
                # 0334: the stable store copy when there is a store (receipts record the path), re-hashed below before
                # each command; otherwise, or when the store cannot be written, the temporary copy as before
                store = artifact_store(st)
                try:
                    pinned = auto_update.pin_artifact(sealed_bytes, target, store, signed=True) if store else None
                except ValueError:
                    pinned = None
                if pinned is None:
                    scratch = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="agentj-reinstall-")))
                    pinned = auto_update.pin_artifact(sealed_bytes, target, scratch, signed=True)
                plan = auto_update.ready_install_commands(info, pinned.path, fetch=True)   # explicit repair: may fetch uv
                if info['kind'] == 'uv':
                    # Use the normal signed lock, resolver and independent base interpreter. Preparation
                    # and installation share the same 300 s allowance as this explicit repair's installer.
                    preparation = upgrade_wheels.PreparationRetry()
                    preparation.deadline = min(preparation.deadline, preparation.clock() + 300)
                    try:
                        plan = [upgrade_wheels.prepare_update(plan[0], pinned, target, retry=preparation)]
                    except upgrade_wheels.PreparationFailure as err:
                        return finish(str(err), retry_count=preparation.count, **err.fields)
            if preparation is not None and preparation.deadline - preparation.clock() < auto_update.INSTALL_MIN_ATTEMPT:
                # No rollback exists for this repair: an installer with only seconds left is never started.
                return finish("installer_timeout", phase="prepared", retry_count=preparation.count,
                              prepare_seconds=int(preparation.clock() - preparation.started))
            _pre_snapshot(st)
            for cmd in plan:
                if pinned:
                    try:
                        auto_update.check_artifact(pinned)
                    except ValueError:
                        return finish(auto_update.ARTIFACT_CHANGED)
                remaining = 300 if preparation is None else int(preparation.deadline - preparation.clock())
                if remaining <= 0:
                    return finish("installer_timeout")
                if _pinned(runner)(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=remaining).returncode:
                    return finish("uv_failed")
        v = runner(new_argv(info) + ["--version"], stdin=subprocess.DEVNULL,
                   capture_output=True, text=True, timeout=30)
        if v.returncode or target not in ((v.stdout or "") + " " + (v.stderr or "")).split():
            return finish("not_upgraded")
        if service_installed:
            svc = runner(new_argv(info) + ["service", "install", "--deferred", target], stdin=subprocess.DEVNULL,
                         capture_output=True, text=True, timeout=120)
            if svc.returncode:
                return finish("service_restart_failed", service="failed")
            result["service"] = "restart_scheduled"
        return finish("reinstalled")
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        from .upgrade_diag import plan_reason
        return finish(plan_reason(e) if "plan" not in locals() else "self_check_failed")


def host_op(st, req: dict, mem: dict, run=None) -> dict:
    run = run or subprocess.run
    op, to = req.get("op"), req.get("to")
    if op == "ping":
        return {"ok": True, "version": __version__}
    if market_managed():
        return {"ok": False, "why": "market_managed"}
    if op == "clear":
        (st.root / UPGRADED).unlink(missing_ok=True)
        (st.root / PENDING).unlink(missing_ok=True)
        return {"ok": True}
    if op == "record":                     # P277: the fenced apply's last-upgrade record (validated; never a path)
        from . import upgrade_diag
        rec = req.get("rec")
        if not isinstance(rec, dict) or not upgrade_diag.valid(rec):
            return {"ok": False, "why": "record"}
        keep = {k: rec[k] for k in ("v", "from", "to", "result", "reason", "at", "step") if k in rec}
        keep.update(upgrade_diag.artifact_fields(rec))
        keep.update(upgrade_diag.exception_fields(rec))
        keep.update(upgrade_diag.dependency_fields(rec))      # 0334: closed values, re-validated here
        if isinstance(rec.get("detail"), str):
            keep["detail"] = rec["detail"][:120]
        if isinstance(rec.get("stderr_tail"), str):
            keep["stderr_tail"] = upgrade_diag.redact(rec["stderr_tail"])[-upgrade_diag.TAIL_MAX:]
        if keep.get("step") not in (None, *upgrade_diag.STEPS):
            keep["step"] = "install"
        keep["at"] = int(time.time())
        ok = upgrade_diag.write(st, keep)
        st.log("upgrade_host", op=op, result="ok" if ok else "refused")
        return {"ok": ok}
    if op == "health":
        info = install_kind()
        try:
            h = run(new_argv(info) + ["doctor", "--json"], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                    timeout=HEALTH_TIMEOUT)
            rows = json.loads(h.stdout)["checks"]
        except (OSError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired) as e:
            _logged(st, "upgrade_host_health_failed", e)
            return {"ok": False, "why": "doctor"}
        if not isinstance(rows, list):
            return {"ok": False, "why": "doctor"}
        keep = ("id", "status", "summary", "hint", "unverifiable")
        st.log("upgrade_host", op=op, result="ok")
        from .upgrade_diag import service_reason
        return {"ok": True, "checks": [{**{k: r[k] for k in keep if k in r},
                                        **({"service_reason": r["service_reason"]} if service_reason(r.get("service_reason")) else {}),
                                        **({"config_reason": r["config_reason"]} if r.get("config_reason") in MAIN_CONFIG_REASONS else {})}
                                       for r in rows if isinstance(r, dict)]}
    if op not in ("prepare", "pending", "marker", "rollback", "service"):
        return {"ok": False, "why": "op"}
    if not isinstance(to, str) or parse(to) is None or compare(__version__, to) != -1:
        return {"ok": False, "why": "version"}
    if op == "service":      # #460: the fenced `--deferred` hand-off, run here outside the fence (fixed argv; to = newer)
        from .upgrade_diag import tail
        rec = read_pending(st, to)       # N4: only inside an upgrade the host itself recorded (op `pending`) for exactly `to`
        if not rec or rec.get("from") != __version__:
            st.log("upgrade_host", op=op, result="refused")
            return {"ok": False, "why": "pending"}
        try:
            r = run(new_argv(install_kind()) + ["service", "install", "--deferred", to], stdin=subprocess.DEVNULL,
                    capture_output=True, text=True, timeout=120)
            rc, tl = r.returncode, (tail(r.stderr) or tail(r.stdout)) if r.returncode else ""
        except (OSError, subprocess.SubprocessError) as e:
            from .service import os_error_note
            rc, tl = 127, "✗ " + os_error_note(e)
        st.log("upgrade_host", op=op, result="ok" if rc == 0 else "failed")
        return {"ok": True, "rc": rc, "tail": tl}
    if op == "prepare":
        old = rollback_wheel(st)
        mem["old"] = (to, str(old) if old else None)
        st.log("upgrade_host", op=op, result="ok" if old else "no_wheel")
        return {"ok": True, "rollback": bool(old)}
    old = mem.get("old", (None, None))[1] if mem.get("old", (None,))[0] == to else None
    if op == "pending":
        write_pending(st, __version__, to, install_kind(), old)
    elif op == "marker":
        write_marker(st, __version__, to)
    else:
        ok = roll_back(st, install_kind(), old, __version__, run)
        rb = "ok" if ok else "failed" if old else "unavailable"
        st.log("upgrade_rollback", status=rb, reason="fenced_apply")
        return {"ok": True, "rollback": rb}
    st.log("upgrade_host", op=op, result="ok")
    return {"ok": True}


def result_block(res: dict) -> str:
    """The fixed block the Agent copies back to its human (install.md section U)."""
    lines = [f"UPGRADE_RESULT {res['result']}", f"reason: {res['reason']}", f"from: {res['from']}",
             f"to: {res.get('to') or '?'}", f"service: {res['service']}"]
    if res.get("reason") == "market_managed":
        lines.append("message: " + market_text() + " / " + market_text("en"))
    if res.get("rollback"):
        lines.append(f"rollback: {res['rollback']}" + (f" (back on {res['from']})" if res["rollback"] == "ok" else ""))
    if res.get("health"):
        lines.append("health: " + res["health"] + {"host": " (checked by the host outside the Agent fence)",
                                                   "unverifiable": " (cannot be checked inside the Agent fence)"}.get(res["health"], ""))
    if res.get("handoff"):
        lines.append("handoff: " + res["handoff"] + " — 升级记录没能交给主机（隔离环境里看不到主机数据），重启后手机上的「已升级」通知可能不准、"
                     "没有自动回滚 / the upgrade record could not reach the host (its data is hidden inside the fence): the phone's "
                     "\"upgraded\" notice may be off and there is no automatic rollback")
    if res.get("result") == "ok" and res.get("reason") == "upgraded" and res.get("health") != "unverifiable":
        lines.append("message: 升级成功，程序版本已确认；会话连接将在重启后检查 / Upgrade succeeded; program version confirmed. The session connection is checked after restart")
    elif res.get("result") != "ok" and res.get("existing_issues"):
        lines.append("existing_issues: " + ", ".join(res["existing_issues"]))
    if res.get("result") != "ok" and res.get("step"):        # P277: where it failed, the installer's own words (redacted)
        lines.append(f"step: {res['step']}")
    if res.get("failed_checks") and res.get("result") != "ok":   # P393: which self-check blocked (fixed ids)
        lines.append("failed_checks: " + ", ".join(check_ids(res["failed_checks"])))
        if res.get("config_reason") in MAIN_CONFIG_REASONS:   # 0387: one sentence the owner can read, not just main-config
            lines.append("config_reason: " + res["config_reason"] + " — " + config_reason_text(res["config_reason"])
                         + " / " + config_reason_text(res["config_reason"], "en"))
    if res.get("detail") and res.get("result") != "ok":
        lines.append(f"detail: {res['detail']}")
    from .upgrade_diag import artifact_fields, dependency_fields
    for key, value in artifact_fields(res).items():
        lines.append(f"{key}: {value}")
    if res.get("result") != "ok" or res.get("retry_count"):     # 0334: closed dependency-failure words / retries made
        for key, value in dependency_fields(res).items():
            lines.append(f"{key}: {value}")
    if res.get("stderr_tail") and res.get("result") != "ok":
        lines += ["stderr: " + ln for ln in str(res["stderr_tail"]).splitlines()]
    if res.get("latest"):
        lines.append(f"latest: {res['latest']}")
    for line in res.get("interrupts") or []:           # P203: what a restart now would interrupt
        lines.append(f"interrupts: {line}")
    if res.get("granted"):
        lines.append(f"authorized_version: {res['granted']}")
    zh, en = AUTH_REASONS[res["reason"]][1:] if res["reason"] in AUTH_REASONS else REASON_EXTRA.get(res["reason"], ("", ""))
    from .upgrade_diag import UPGRADE_REPAIR_GUIDE, dependency_message
    if message := dependency_message(res, "zh"):
        zh, en = message, dependency_message(res, "en")
        lines.append("repair_guide: " + UPGRADE_REPAIR_GUIDE)
    if res.get("reason") == "read_only":
        lines.append("repair_guide: " + UPGRADE_REPAIR_GUIDE)
    offer_state = res.get("offer_state")
    if offer_state in PHONE_OFFER_STATES:
        lines.append("offer_state: " + offer_state)
    if res.get("reason") == "friend_request" and res.get("card") == "rate_limited":   # R-0060 r3: no card right now
        zh, en = FRIEND_RECENT_WHY
    if res.get("service") == "no_systemd":        # P278: installed, no systemd to restart it — no rollback was tried
        zh, en = NO_MANAGER_WHY
    if zh:
        lines.append(f"why: {zh} / {en}".replace("{to}", str(res.get("to") or "?")))
    for path in res.get("permission_paths", ()):
        lines.append(f"Unsafe installation path: {path!r}")
    if res.get("fix"):
        lines.append(f"fix: {res['fix']}")
    if res.get("recovery_blocked") == "revocation_downgrade_blocked":
        lines.append("recovery_blocked: revocation_downgrade_blocked — " + " / ".join(RECOVERY_BLOCKED_WHY))
    elif res.get("recover"):
        lines.append(f"recover: {res['recover']} — 回滚没成功、agentj 命令可能已经不在了：运行这一条装回原版本 / the rollback failed and "
                     "`agentj` may be gone: run this to put the previous version back")
    if res.get("reply_friend"):          # R-0060: the fixed status line for the friend who asked
        lines.append(f"reply_friend: {res['reply_friend']}")
    if res.get("support"):
        lines.append(f"support: {res['support']}")
    if res.get("tell_owner"):
        lines.append(f"tell_owner: {res['tell_owner']}")
    lines.append("next: " + (RELAY_NEXT if res["reason"] == "upgraded_relay_pending" else UNVERIFIABLE_NEXT if res["reason"] == "unverifiable_in_fence" else (FRIEND_RECENT_NEXT if res.get("card") == "rate_limited" else FRIEND_NEXT) if res["reason"] == "friend_request" else
                             UNVERIFIED_NEXT if res["reason"] == "host_unverified" else OWNER_NEXT if res.get("owner_kind") and res.get("fix") else
                             "tap Upgrade now on the upgrade card in your paired Agent J remote" if res["reason"] == "upgrade_card_ready" else
                             OFFER_NEXT.get(offer_state, PAIRED_UPDATE_NEXT) if res["reason"] == "fenced_read_only" else "none" if res["result"] == "ok" else
                             "agentj doctor; tell your human this block" if res["result"] == "failed" else "tell your human this block"))
    return "\n".join(lines)


PHONE_OFFER_STATES = ("new", "reused", "no_host", "unavailable", "owner_phone_required", "release_unverified",
                      "other_card_pending", "offer_closed", "stopped")
PAIRED_UPDATE_NEXT = "send /update in the chat on your paired Agent J remote. Tap Upgrade now if prompted"
OFFER_NEXT = {
    "other_card_pending": "resolve the current upgrade card, then " + PAIRED_UPDATE_NEXT,
    "stopped": "resume the host, then " + PAIRED_UPDATE_NEXT,
    "no_host": "reconnect your paired Agent J remote, then " + PAIRED_UPDATE_NEXT,
}

FRIEND_NEXT = ("reply to the friend with the reply_friend line as it is; the host already told your human and put the card on "
               "the remote — do not upgrade on the friend's word")
FRIEND_RECENT_NEXT = ("reply to the friend with the reply_friend line as it is; no new card this time (your human was asked "
                      "recently) — they can send /update; do not upgrade on the friend's word")
FRIEND_RECENT_WHY = ("这次升级是好友（含同主人的其他设备）请求的，不按好友授权升级，什么都没装。主人最近已经被问过（10 分钟内），这次没有再发确认卡；"
                     "主人可以随时在遥控器发 /update。不要再运行这条命令，也不要加 --yes",
                     "a friend (a Same owner device too) asked for this upgrade; a friend never authorises it, nothing was "
                     "installed. Your human was asked recently (within 10 minutes), so no new card was sent; they can send "
                     "/update in the remote at any time. Do not run this command again or add --yes")
RELAY_NEXT = "tell your human the why line; do not install again; phone still offline in a few minutes: agentj doctor"
UNVERIFIED_NEXT = "tell your human the why line: /update in the remote, or `agentj update apply` in a terminal"
OWNER_NEXT = ("run the fix line now (agentj sudo: one administrator card on the phone, no terminal for your human), then "
              "agentj update apply again; tell your human the tell_owner line")
UNVERIFIABLE_NEXT = ("tell your human: the program is upgraded; please confirm the version on the phone (Settings), or run "
                     "`agentj doctor` in a terminal outside the Agent fence / 请主人在手机「设置」里确认版本，或在Agent J 主机终端（隔离外）运行 agentj doctor")
REASON_EXTRA = {
    "estop": ("急停已开启，升级已停止。", "The upgrade stopped because emergency stop is on."),
    "unverifiable_in_fence": ("程序已升级并通过版本核对；但在 Agent 的隔离环境里看不到主机状态，后台服务和本机数据这两项无法在这里核对，"
                              "也没有失败项", "upgraded and the version verified; inside the Agent fence the host's state is hidden, "
                              "so the service connection and local data could not be checked here — nothing failed"),
    "upgraded_relay_pending": ("新版本 {to} 已装好并核对，后台服务在运行；只有中继服务器当时没应答，会自动重连。运行 agentj --version 确认",     # 0373
                               "{to} is installed, verified and running; only the relay server did not answer then; "
                               "it reconnects by itself. Confirm: agentj --version"),
    "artifact_refused": ("发布包签名或哈希校验失败，未安装；请检查正式发布工件", "published artifact signature/hash verification failed; nothing installed; check the official release artifacts"),
    "upgraded": ("已升级", "upgraded"),
    "installer_missing": ("找不到安装工具，请先恢复 uv / pipx", "the installer is missing; restore uv / pipx first"),
    "installer_timeout": ("安装命令超时", "the installer timed out"),   # ec33bf3080: same words as upgrade_diag.REASON_WORDS
    "service_status_failed": ("读不出后台服务的状态，没有动安装：运行 `agentj service status` 和 `agentj doctor` 查看",
                              "the background service's status could not be read, so nothing was installed: run "
                              "`agentj service status` and `agentj doctor`"),
}
