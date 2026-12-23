"""Agent J fence; developer reference: documentation/notes/P0262-HOST-REFERENCE.md."""
from __future__ import annotations

import contextlib
import os
import re
import shutil
import stat
import subprocess
import sys
import threading

_HIDE_ENV = ("WAYLAND_DISPLAY", "DISPLAY", "XAUTHORITY", "HYPRLAND_INSTANCE_SIGNATURE",
             "SWAYSOCK", "I3SOCK", "TMUX", "TMUX_PANE", "STY", "SSH_AUTH_SOCK", "GNOME_KEYRING_CONTROL", "KITTY_LISTEN_ON",
             "AGENTJ_STATE_DIR", "AGENTJARVIS_STATE_DIR", "EMACS_SOCKET_NAME", "SCREENDIR", "JUPYTER_RUNTIME_DIR",
             "DBUS_SESSION_BUS_ADDRESS", "DBUS_STARTER_ADDRESS", "DBUS_STARTER_BUS_TYPE", "SYSTEMD_BUS_ADDRESS")
# terminal multiplexers / editors that let a client run something in *their* (unfenced) panes: every variable they export
# (herdr: HERDR_SOCKET_PATH, HERDR_PANE_ID …; zellij: ZELLIJ_SESSION_NAME …; wezterm: WEZTERM_UNIX_SOCKET …; kitty; nvim;
# VS Code's IPC handles). Unset by prefix, so a new variable of the same tool is covered too (fixed after L3, G-A56).
_HIDE_PREFIX = ("HERDR_", "ZELLIJ", "WEZTERM_", "KITTY_", "TMUX", "NVIM", "VSCODE_IPC_HOOK", "VSCODE_GIT_IPC")
_CONTAINER_ENV = ("DOCKER_HOST", "CONTAINER_HOST", "DOCKER_CONTEXT", "PODMAN_HOST")
# Control sockets outside the runtime dir and /tmp (G-A56): a client of any of these can make an unfenced process run a
# command (herdr / screen / wezterm / emacs / Jupyter) or, for the container engines, mount the host's files (docker group =
# root). Directories are hidden whole (Linux: an empty tmpfs on top; macOS: no read, no write, no unix-socket connect).
_CTL_DIRS = (".config/herdr", "Library/Application Support/herdr", ".screen", ".local/share/wezterm", ".emacs.d/server",
             ".config/emacs/server", ".local/share/jupyter/runtime", "Library/Jupyter/runtime")
_CONTAINER_DIRS = (".docker/run", ".docker/desktop", ".colima", ".lima", ".orbstack/run", ".rd",
                   ".local/share/containers/podman/machine")
_CONTAINER_SOCKETS = ("/run/docker.sock", "/var/run/docker.sock", "/run/containerd/containerd.sock", "/run/podman/podman.sock",
                      "/run/buildkit/buildkitd.sock", "/var/snap/lxd/common/lxd/unix.socket", "/var/lib/lxd/unix.socket",
                      "/var/lib/incus/unix.socket", "/run/libvirt/libvirt-sock", "/var/run/libvirt/libvirt-sock")
_SYSTEM_SOCKETS = ("/run/ssh-unix-local/socket",)   # systemd's AF_UNIX sshd entry: a login as this user, outside the fence
MAX_SOCKETS = 256                                   # bound on the per-start socket list (argv size)
# F14: credential files read-only (who may log in, the X cookie); unit paths and environment.d below.
_RO_FILES = (".ssh/authorized_keys", ".ssh/authorized_keys2", ".Xauthority")
_RUNTIME_BACK = ()


FENCED_ENV = "AGENTJ_FENCED"
_SOCK_ENV = ("AGENTJ_ELEVATE_SOCK", "AGENTJ_PERM_SOCK", "AGENTJ_CAPABILITY_SOCK", "AGENTJ_RECALL_SOCK")
MOUNTINFO = "/proc/self/mountinfo"


def inside(environ=None) -> bool:
    """Developer reference: documentation/notes/P591-FENCE-REFERENCE.md."""
    env = os.environ if environ is None else environ
    if env.get(FENCED_ENV) == "1":
        return True
    for k in _SOCK_ENV:
        sock = env.get(k) or ""
        if os.path.basename(os.path.dirname(sock)) == "agentperm":
            root = os.path.dirname(os.path.dirname(sock))
            break
    else:
        return False
    if sys.platform == "darwin":
        try:
            os.listdir(root)
        except PermissionError:
            return True
        return False
    real = os.path.realpath(root)
    try:
        with open(MOUNTINFO, encoding="utf-8", errors="replace") as f:
            for line in f:
                head, _, tail = line.partition(" - ")
                parts = head.split()
                if len(parts) > 4 and parts[4].replace("\\040", " ") == real and tail.split()[:1] == ["tmpfs"]:
                    return True
    except OSError:
        pass
    return False


HIDDEN_STATE = ("在 Agent 的隔离环境里看不到主机状态（这里的状态目录是空的），这不代表任务、配对或设置丢了，不用重新初始化或重新配对。"
                "{also}只读查看：agentj status、agentj tasks list、agentj devices（由主机回答）；要改设置，请主人在手机上操作，"
                "或在 Agent J 主机终端（隔离外）运行这条命令。 / The host's state is hidden inside the Agent's isolation (its folder "
                "is empty here); that does not mean tasks, pairing or settings are lost, and nothing needs re-initialising or "
                "re-pairing. Read-only: agentj status, agentj tasks list, agentj devices (answered by the host); to change "
                "settings, ask the owner on the phone or run this command in a terminal on the Agent J host (outside the fence).")


def hidden_state(also: str = "") -> str:
    """#467: honest fenced replacement for every "not initialised" / "no Agent" answer (bilingual, one line)."""
    return HIDDEN_STATE.format(also=also)


def _real(p: str) -> str:
    return os.path.realpath(os.path.expanduser(p))


def code_paths() -> list[str]:
    """Developer reference: documentation/notes/P591-FENCE-REFERENCE.md."""
    pkg = os.path.dirname(os.path.abspath(__file__))
    out = [pkg]
    parent = os.path.dirname(pkg)
    if os.path.exists(os.path.join(parent, "agentj")) and os.path.exists(os.path.join(parent, "pyproject.toml")):
        out.append(parent)          # source checkout: host/ (launcher + .venv + tests)
    if sys.prefix != sys.base_prefix:
        out.append(sys.prefix)      # the venv agentj runs in (a dependency there would run in serve too)
    base, home = _real(sys.base_prefix), _real("~")
    if not _under(home, base) and base not in (_real("~/.local"), _real("~/.local/share")):
        out.append(base)            # its interpreter + stdlib, when that is a dedicated directory (kept only if writable)
    paths = sorted({_real(p) for p in out if os.access(p, os.W_OK)})
    return [p for p in paths if not any(q != p and _under(p, q) for q in paths)]   # a parent covers its children


def code_ro(home: str | None = None) -> list[str]:
    """#455 F3 B / N4-1: an installed agentj's venv + uv interpreter folder, read-only in the fence (not a checkout)."""
    pkg = os.path.dirname(os.path.abspath(__file__))
    parent = os.path.dirname(pkg)
    if sys.prefix == sys.base_prefix or (os.path.exists(os.path.join(parent, "agentj"))
                                         and os.path.exists(os.path.join(parent, "pyproject.toml"))):
        return []
    h, venv, base = _real(home or "~"), _real(sys.prefix), _real(sys.base_prefix)
    if not _under(_real(pkg), venv):
        return []
    up = os.path.dirname(base)       # uv: …/uv/python holds the cpython-3.13 link and its target
    out = [venv, up if os.path.basename(up) == "python" and os.path.basename(os.path.dirname(up)) == "uv" else base]
    return sorted({p for p in out if _under(p, h) and p != h and p not in (_real(h + "/.local"), _real(h + "/.local/share"))})


def ro_trees(home: str | None = None, environ=None) -> list[str]:
    """#455 F3 B: harness install trees + the installed agentj (read-only in every fence)."""
    from .binaries import SETUP, trees
    env = dict(os.environ if environ is None else environ)
    if home:
        env["HOME"] = home
    if not sys.platform.startswith("linux"):
        return []
    npm = _real(os.path.join(env.get("HOME") or "~", SETUP))     # R14's official-source install prefix (not a pin tree)
    return sorted({t for _, t in trees(env)} | set(code_ro(env.get("HOME"))) | ({npm} if os.path.isdir(npm) else set()))


SELF_UPDATE = re.compile(r"(?is)(?:auto-?update|self-?update|upgrade|update failed).{0,300}?(?:read-only file system|erofs|eacces|"
                         r"permission denied)|(?:read-only file system|erofs).{0,300}?(?:/installs/|/versions/|\.opencode)")
SELF_UPDATE_TEXT = {"zh": "在隔离环境里不能自更新 {name}（安装目录在隔离里只读）。请在手机发 /update，或让主机更新。",
                    "en": "{name} cannot update itself inside the fence (its install folder is read-only there). "
                          "Send /update from the phone, or let the Agent J host update it."}
_NAMES = {"claude": "Claude Code", "codex": "Codex", "opencode": "OpenCode"}


def self_update_note(kind: str, text: str, lang: str = "zh") -> str | None:
    """#455 F3 B ②: a harness's own update failed on its read-only tree → one clear line."""
    if not isinstance(text, str) or not SELF_UPDATE.search(text[-4000:]):
        return None
    return SELF_UPDATE_TEXT["en" if lang == "en" else "zh"].format(name=_NAMES.get(kind, kind))


def other_states(st, home: str | None = None) -> list[str]:
    """The default state path and the ≤ 0.9 one (`~/.local/state/agentjarvis-alpha`) when they hold something other than
    st.root: the legacy symlink left by the 0.10 move resolves to st.root and needs nothing more (hidden with it); a real
    old directory next to a newer one (a second identity: keys, devices) is hidden as well. Real paths, outermost only."""
    from .state import default_state, legacy_state
    root = _real(str(st.root))
    out = []
    for p in (legacy_state(home), default_state(home)):
        if not os.path.lexists(p):
            continue
        r = _real(str(p))
        if os.path.isdir(r) and not _under(r, root) and not _under(root, r) and r not in out:
            out.append(r)
    from .instance import foreign_paths
    out += [p for p in foreign_paths(st, home) if p not in out]
    try:
        from .asr import shared_root
        shared = shared_root(home)
        if not inside() and not os.path.lexists(shared):
            os.makedirs(shared, mode=0o700, exist_ok=True)
        r = _real(str(shared))
        h = _real(home or os.path.expanduser("~"))
        if (os.path.isdir(r) and not os.path.islink(shared) and r not in out and not _under(r, root) and not _under(root, r)
                and r != h and not _under(h, r)):
            out.append(r)
    except Exception:  # noqa: BLE001 — never a reason not to start the fence
        pass
    return out


def state_aliases(st, home: str | None = None) -> list[str]:
    """Unresolved paths that lead into a state directory (the legacy symlink): for rules that match a path literally."""
    from .state import default_state, legacy_state
    return [str(p) for p in (legacy_state(home), default_state(home)) if os.path.islink(p)]


def protected_paths(st) -> list[str]:
    """What the agent must not see or change; its working folder may not be inside any of these."""
    from .preferences import path as preferences_path
    return sorted({_real(str(st.root)), _real(str(preferences_path().parent))} | set(other_states(st)))


def _under(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def hide_env(environ=None, allow_docker: bool = False) -> list[str]:
    """Names of the variables the Agent must not inherit: the fixed list, everything a multiplexer / editor exports (by
    prefix) and, unless the human allowed it, where the container engine lives."""
    env = os.environ if environ is None else environ
    out = list(_HIDE_ENV)
    out += sorted(k for k in env if k.startswith(_HIDE_PREFIX) and k not in out)
    if not allow_docker:
        out += [k for k in _CONTAINER_ENV if k not in out]
    return out


_MAIN_ENV = frozenset({
    "PYTHONPATH", "PYTHONDONTWRITEBYTECODE", "PYTHONNOUSERSITE", "MCP_TOOL_TIMEOUT", "TERM", "COLORTERM",
    # Existing one-time permission-tool claim in serve.new_perm_env (unchanged).
    "AGENTJ_PERM_SOCK", "AGENTJ_PERM_TOKEN", "AGENTJ_PERM_WAIT", "AGENTJ_PERM_CLAIM",
    "AGENTJ_INSTANCE",
    # Already exported by serve.start BEFORE every harness spawn; socket mounts unchanged.
    "AGENTJ_ELEVATE_SOCK", "AGENTJ_CAPABILITY_SOCK", "AGENTJ_RECALL_SOCK", "AGENTJ_FRIENDS_SOCK", "AGENTJ_RECALL_INDEX",
    # Existing per-launch local OpenCode server authentication in opencode_env (unchanged).
    "OPENCODE_SERVER_PASSWORD", "OPENCODE_SERVER_USERNAME", "OPENCODE_CONFIG_CONTENT", "OPENCODE_CONFIG", "OPENCODE_CONFIG_DIR",
    "FAKE_CLAUDE_LOG", "FAKE_CLAUDE_SCRIPT", "FAKE_CLAUDE_USER_SETTINGS", "FAKE_PREP_SLEEP", "FAKE_NO_HANDOVER",
    "FAKE_CTX_USED", "FAKE_FRESH_WINDOWS", "FAKE_CX_LOG", "FAKE_CX_SANDBOX", "FAKE_CX_POLICY", "FAKE_CX_THREADS",
    "FAKE_CX_THREAD_SANDBOX", "FAKE_OC_LOG", "FAKE_OC_AGENT_RULES", "FAKE_OC_STORE", "FAKE_OC_ENV_LOG", "FAKE_OC_SESSIONS",
    "FAKE_OC_SUBAGENTS", "FAKE_OC2_SUBAGENTS", "FAKE_OC2_NO_INHERIT", "FAKE_OC2_GENERAL_RULES",
    "FAKE_ACP_AUTH", "FAKE_ACP_AUTH_DATA", "FAKE_ACP_DSH", "FAKE_ACP_LOG", "FAKE_ACP_MODE",
    "FAKE_ACP_PROMPT_CODE", "FAKE_ACP_PROMPT_ERR", "FAKE_ACP_SESSIONS",
})


def _native_model_keys(kind, name):
    """Names only: the Host-only pinned native Relay adapter opts in, never a bot/config JSON.

    Values are an unchanged subset of the supplied existing environment. No
    credential source is read and no general secret allowlist is accepted.
    """
    if name is None:
        return set()
    if kind != 'codex' or name != 'AGENTSRELAY_OPENAI_KEY':
        raise ValueError('unsupported native model key')
    return {name}


def launch_environment(base=None, allow_docker: bool = False, kind: str = "codex", *, native_model_key=None) -> dict:
    """Strict subset of the existing child environment; adds no values or authority.

    Reuse the established harness whitelist and the main-session tool claim names.
    Filtering occurs before bwrap exec, not just before its child starts.
    """
    from .peer_session import clean_env, codex_user_model, SECRETISH
    if kind == "claude" and (base is None or base is os.environ):
        from .claude_auth import subscription_environment
        env = subscription_environment(os.environ)
    else:
        env = dict(os.environ if base is None else base)
    if env.get("PATH"):
        env["PATH"] = owner_path(env)
    model_keys = _native_model_keys(kind, native_model_key)
    keep = set(_MAIN_ENV | (frozenset(_CONTAINER_ENV) if allow_docker else frozenset())) | model_keys
    if kind == "opencode":
        # Main-session configuration is constructed before this boundary. Peer
        # sessions build their own configuration after clean_env; their narrower
        # OPENCODE_DISABLE_* carry rule must not erase the main session's config.
        # Preserve original bytes only, never arbitrary secret-looking settings.
        keep.update(name for name in env if name.startswith("OPENCODE_") and not SECRETISH.search(name))
    if kind == "kimi":
        keep.update(name for name in env if name.startswith("KIMI_") and not SECRETISH.search(name))
    if kind == "qwen":
        keep.update(name for name in env if name.startswith("QWEN_") and not SECRETISH.search(name))
    if kind == "dsh":
        keep.update(name for name in env if name.startswith("DSH_") and not SECRETISH.search(name))
    if kind == "codex":
        # Same owner-selected native provider reference used by peer_session.
        # Only its env_key NAME is added; values still come from the original input.
        import re
        name = (codex_user_model(env).get("provider_table") or {}).get("env_key")
        if isinstance(name, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", name):
            keep.add(name)
    clean = clean_env(kind, env, extra_keep=keep)
    hidden = set(hide_env(env, allow_docker))
    return {name: env[name] for name in clean if name in env and name not in hidden}


PLAN_KEY_ENV = ("ARK_CODING_PLAN_API_KEY", "BAILIAN_TOKEN_PLAN_API_KEY", "KIMI_API_KEY",
                "ARK_AGENT_PLAN_API_KEY")


def _host_elevate_socket(host_state):
    from .state import State
    from .elevate import SOCK_NAME
    if not isinstance(host_state, State):
        return None
    try:
        raw = os.fspath(host_state.perm_dir)
        if '..' in raw.split(os.sep):
            return None
        directory = os.path.abspath(raw)
        current = directory
        while True:
            if stat.S_ISLNK(os.lstat(current).st_mode):
                return None
            parent = os.path.dirname(current)
            if parent == current:
                break
            current = parent
        folder = os.lstat(directory)
        path = os.path.join(directory, SOCK_NAME)
        endpoint = os.lstat(path)
        if not stat.S_ISDIR(folder.st_mode) or folder.st_uid != os.getuid() or stat.S_IMODE(folder.st_mode) != 0o700:
            return None
        if not stat.S_ISSOCK(endpoint.st_mode) or endpoint.st_uid != os.getuid() or stat.S_IMODE(endpoint.st_mode) != 0o600:
            return None
        return path
    except (OSError, TypeError, ValueError):
        return None


def auxiliary_environment(base=None, kind: str = "claude", extra_keep=(), plan_keys: bool = False, host_state=None, *, native_model_key=None) -> dict:
    """Tasks/bots authenticate from native storage, never serve's secret environment — except the plan keys
    (PLAN_KEY_ENV) when `plan_keys` (the owner's own tasks; bots never pass it).

    The permission socket claim is generated per task, not inherited host authority.
    """
    from .peer_session import clean_env
    env = dict(os.environ if base is None else base)
    plans = set(PLAN_KEY_ENV) if plan_keys else set()
    model_keys = _native_model_keys(kind, native_model_key)
    extra_keep = set(extra_keep) | {k for k in _MAIN_ENV if k.startswith("FAKE_")} | {"AGENTJ_INSTANCE"}
    if host_state is not None:
        env.pop("AGENTJ_ELEVATE_SOCK", None)
        extra_keep.discard("AGENTJ_ELEVATE_SOCK")
        endpoint = _host_elevate_socket(host_state)
        if endpoint is not None:
            env["AGENTJ_ELEVATE_SOCK"] = endpoint
            extra_keep.add("AGENTJ_ELEVATE_SOCK")
    clean = clean_env(kind, env, extra_keep=extra_keep | plans | model_keys)
    hidden = set(hide_env(env))
    return {k: v for k, v in clean.items() if k not in hidden
            and (k in model_keys or not k.startswith("AGENTSRELAY_"))
            and (k in plans or k in model_keys or not (k.endswith(("_TOKEN", "_API_KEY")) or k == "CLAUDE_CODE_OAUTH_TOKEN"))
            and (k in extra_keep or k in plans or k in model_keys or not k.endswith("_KEY"))}


def _env_dirs(env) -> list[str]:
    """Socket directories named by the environment (a herdr / screen / tmux / Jupyter started with a custom location)."""
    out = []
    for k in ("HERDR_SOCKET_PATH", "HERDR_CLIENT_SOCKET_PATH"):
        if env.get(k, "").startswith("/"):
            out.append(os.path.dirname(env[k]))
    for k in ("SCREENDIR", "JUPYTER_RUNTIME_DIR",
             "DBUS_SESSION_BUS_ADDRESS", "DBUS_STARTER_ADDRESS", "DBUS_STARTER_BUS_TYPE", "SYSTEMD_BUS_ADDRESS"):
        if env.get(k, "").startswith("/"):
            out.append(env[k])
    if env.get("TMUX_TMPDIR", "").startswith("/"):
        out.append(os.path.join(env["TMUX_TMPDIR"], f"tmux-{os.getuid()}"))
    if env.get("XDG_CONFIG_HOME", "").startswith("/"):
        out.append(os.path.join(env["XDG_CONFIG_HOME"], "herdr"))
    return out


def control_dirs(home: str, environ=None, allow_docker: bool = False, workdir: str | None = None,
                 mac: bool | None = None, uid: int | None = None) -> list[str]:
    """Developer reference: documentation/notes/P591-FENCE-REFERENCE.md."""
    env = os.environ if environ is None else environ
    cand = [os.path.join(home, rel) for rel in _CTL_DIRS] + _env_dirs(env)
    if not allow_docker:
        cand += [os.path.join(home, rel) for rel in _CONTAINER_DIRS]
    if (sys.platform == "darwin") if mac is None else mac:   # no mount namespace: /tmp and $TMPDIR are shared, so their per-user socket folders too
        uid, tmpd = os.getuid() if uid is None else uid, env.get("TMPDIR") or "/private/tmp"
        user = env.get("USER") or str(uid)
        from .browser_ego import MAC_APP
        cand += [str(MAC_APP), os.path.join(home, ".local/share/ego"),
                 os.path.join(home, "Library/Application Support/ego lite")]
        cand += ["/private/tmp/uscreens", "/private/tmp/screens", f"/private/tmp/zellij-{uid}", os.path.join(tmpd, f"zellij-{uid}"),
                 f"/private/tmp/emacs{uid}", os.path.join(tmpd, f"emacs{uid}"), os.path.join(tmpd, f"nvim.{user}")]
        if not allow_docker:   # sockets as paths: SBPL's subpath also matches the file itself
            cand += list(_CONTAINER_SOCKETS)
    else:
        cand.append("/run/screen")
    work = _real(workdir) if workdir else None
    out = []
    for c in cand:
        r = _real(c)
        if r in ("/", _real(home)) or (work and _under(work, r)) or r in out:
            continue
        out.append(r)
    return out


def control_sockets(environ=None, allow_docker: bool = False) -> list[str]:
    """Developer reference: documentation/notes/P591-FENCE-REFERENCE.md."""
    env = os.environ if environ is None else environ
    out: list[str] = []

    def add(p):
        try:
            r = _real(p)
            if os.path.exists(r) and stat.S_ISSOCK(os.stat(r).st_mode) and r not in out:
                out.append(r)
        except OSError:
            pass
    for p in _SYSTEM_SOCKETS:
        if os.access(p, os.W_OK):
            add(p)
    if not allow_docker:
        for p in _CONTAINER_SOCKETS:
            if os.access(p, os.W_OK):
                add(p)
        for k in _CONTAINER_ENV:
            v = env.get(k, "")
            if v.startswith("unix://"):
                add(v[len("unix://"):])
    uid = os.getuid()
    try:
        with open("/proc/net/unix", encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()[1:]
    except OSError:
        lines = []
    for ln in lines:
        f = ln.split(None, 7)
        if len(f) < 8 or not f[7].startswith("/") or f[5] != "01" or int(f[3], 16) & 0x10000 == 0:
            continue                                    # only bound, listening, path (not abstract) sockets
        try:
            if os.lstat(f[7]).st_uid == uid:
                add(f[7])
        except (OSError, ValueError):
            pass
    return out


def _foreign_state(sock: str, root: str, home: str, work: str) -> str | None:
    """The Agent J state folder (the one holding `agentperm/`, ≤ 3 levels up) a listed socket lives in, when that is not
    this fence's own and holds none of root / HOME / the working folder (see bwrap_argv). None otherwise."""
    d = os.path.dirname(sock)
    for _ in range(3):
        try:
            if os.path.isdir(os.path.join(d, "agentperm")) and not os.path.islink(d):
                if _under(d, root) or any(_under(x, d) for x in (root, home, work)):
                    return None
                return d
        except OSError:
            return None
        if os.path.dirname(d) == d:
            return None
        d = os.path.dirname(d)
    return None


def ancestors(paths) -> list[str]:
    """Developer reference: documentation/notes/P591-FENCE-REFERENCE.md."""
    out = set()
    for p in paths:
        a = os.path.dirname(p)
        while a and a != os.sep:
            par = os.path.dirname(a)
            if os.path.isdir(a) and os.access(par, os.W_OK):
                out.add(a)
            a = par
    return sorted(out, key=lambda x: (x.count(os.sep), x))


def _manager_unit_paths(environ) -> list[str]:
    """Developer reference: documentation/notes/P591-FENCE-REFERENCE.md."""
    if os.environ.get("AGENTJ_TEST") == "1":
        return []
    canonical = f"/run/user/{os.getuid()}"
    runtime = canonical if any(os.path.exists(os.path.join(canonical, p)) for p in
                               ("bus", "systemd/private")) else environ.get("XDG_RUNTIME_DIR") or canonical
    if not any(os.path.exists(os.path.join(runtime, p)) for p in ("bus", "systemd/private")):
        return []
    busctl = exe("busctl")
    env = {"PATH": "/usr/bin:/bin", "LANG": "C", "XDG_RUNTIME_DIR": runtime}
    import json
    if not os.path.exists(os.path.join(runtime, "systemd/private")):
        probe = subprocess.run([busctl, "--user", "--json=short", "call", "org.freedesktop.DBus",
                                "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameHasOwner", "s",
                                "org.freedesktop.systemd1"], env=env, capture_output=True, text=True, timeout=5)
        try:
            owner = json.loads(probe.stdout) if probe.returncode == 0 and len(probe.stdout) < 1024 else {}
            if owner == {"type": "b", "data": [False]}:
                return []
            if owner != {"type": "b", "data": [True]}:
                raise ValueError
        except (ValueError, TypeError):
            raise OSError("cannot verify user manager presence") from None
    r = subprocess.run([busctl, "--user", "--json=short", "get-property", "org.freedesktop.systemd1",
                        "/org/freedesktop/systemd1", "org.freedesktop.systemd1.Manager", "UnitPath"],
                       env=env, capture_output=True, text=True, timeout=5)
    import json
    try:
        v = json.loads(r.stdout) if r.returncode == 0 and len(r.stdout) <= 1048576 else {}
        paths = v.get("data")
        if v.get("type") != "as" or not isinstance(paths, list) or len(paths) > 2048 or any(
                not isinstance(p, str) or not p.startswith("/") or len(p) > 4096 for p in paths):
            raise ValueError
        return paths
    except (ValueError, AttributeError):
        raise OSError("cannot verify user manager unit paths") from None


def env_dirs(home, env) -> list[str]:
    return [os.path.join(h, "environment.d") for h in (home + "/.config", env.get("XDG_CONFIG_HOME") or "") if h[:1] == "/"]


def service_paths(home: str, environ=None, lists=True) -> list[str]:
    """Developer reference: documentation/notes/P591-FENCE-REFERENCE.md."""
    env = os.environ if environ is None else environ
    roots = [os.path.join(home, ".config/systemd"), os.path.join(home, ".local/share/systemd")] + env_dirs(home, env)
    roots += [os.path.join(env[k], "systemd") for k in ("XDG_CONFIG_HOME", "XDG_DATA_HOME")
              if env.get(k, "").startswith("/")]
    for key, default in (("XDG_CONFIG_DIRS", "/etc/xdg"), ("XDG_DATA_DIRS", "/usr/local/share:/usr/share")) if lists else ():
        roots += [os.path.join(p, "systemd/user") for p in (env.get(key) or default).split(":") if p.startswith("/")]
    # Empty override entries retain defaults; retaining them even without an empty
    # entry narrows authority and also covers a live manager with an older env.
    roots += [os.path.abspath(p) for p in env.get("SYSTEMD_UNIT_PATH", "").split(":") if p]
    roots += _manager_unit_paths(env)
    return sorted(set(roots + [_real(p) for p in roots]))


def service_roots(home: str, environ=None, visible=lambda p: True) -> list[str]:
    """The user service dirs + the resolved targets of unit symlinks inside them (the fence makes all of them read-only)."""
    roots = [p for p in service_paths(home, environ) if visible(p)]
    if any(p == "/" or _under(_real(p), "/proc") for p in roots):
        raise OSError("unit path conflicts with process isolation")
    # A unit symlink may point to a writable project file outside these directories.
    # Protect its resolved target too; a read-only directory alone cannot do that.
    targets, seen = set(), set()
    pending = list(roots)
    while pending:
        base = pending.pop()
        real = _real(base)
        if real in seen or not os.path.isdir(base):
            continue
        seen.add(real)
        if len(seen) > 1024:
            raise ValueError("user service alias tree too large")
        for entry in os.scandir(base):
            if entry.is_symlink() and (entry.is_file() or entry.is_dir()):
                targets.add(_real(entry.path))
            if entry.is_dir():
                pending.append(entry.path)
    return roots + sorted(p for p in targets if visible(p) and p not in roots)


VIEW_MAX = 1024     # entries one directory view mounts one by one (bwrap takes 9000 arguments; its time grows with the square)


def service_mounts(home: str, environ=None, visible=lambda p: True) -> list[str]:
    """Developer reference: documentation/notes/P591-FENCE-REFERENCE.md."""
    roots, views, a = service_roots(home, environ, visible), set(), []
    for root in roots:
        p = root
        while not os.path.exists(p):
            p = os.path.dirname(p)
        if p != root:
            views.add(p)
        alias = root
        while alias != os.path.dirname(alias):
            if os.path.islink(alias):
                views.add(os.path.dirname(alias))
            alias = os.path.dirname(alias)
    if "/" in views:
        raise OSError("unit path needs unsupported root directory view")
    views = sorted(p for p in views if not any(q != p and _under(p, q) for q in views))
    holds = lambda p: any(_under(q, p) for q in roots)  # noqa: E731
    def dangles(link):
        # The target sits in a folder the fence hides (/tmp), and only the search lists lead there: the link simply stays.
        # The user's own unit folders and those the live manager reads may never lead there (review F2): they still refuse.
        return not visible(_real(link)) and not any(_under(q, link) for q in service_paths(home, environ, lists=False))
    def in_place(p, children):
        # Too many entries to rebuild: the real directory stays, itself read-only. No entry can be added, removed or swapped,
        # so a link or an absent unit folder needs no mount. Folders and dotfiles stay writable inside, other files while they fit.
        first, rest = [], []
        for child in (os.path.join(p, name) for name in sorted(children)):
            if os.path.islink(child):
                if holds(child) and not visible(_real(child)) and not dangles(child):
                    raise OSError("unit path links into a hidden directory")
            elif os.path.lexists(child):
                (first if os.path.isdir(child) or os.path.basename(child)[0] == "." else rest).append(child)
        if len(first) > 2 * VIEW_MAX:
            raise ValueError("user service directory view too large")
        a.extend(["--bind", p, p])
        for child in first + rest[:max(0, VIEW_MAX - len(first))]:
            mount(child) if holds(child) else a.extend(["--bind", child, child])
        a.extend(["--remount-ro", p])
    def mount(p):
        if p in roots:
            if os.path.exists(p):
                a.extend(["--ro-bind", _real(p), p])
            else:
                a.extend(["--tmpfs", p, "--remount-ro", p])
            return
        children = set(os.listdir(p)) if os.path.isdir(p) else set()
        if len(children) > VIEW_MAX:
            return in_place(p, children)
        a.extend(["--tmpfs", p])
        children |= {q[len(p.rstrip("/")) + 1:].split("/", 1)[0] for q in roots if _under(q, p) and q != p}
        for name in sorted(children):
            child = os.path.join(p, name)
            link = os.path.islink(child)
            if holds(child) and not (link and dangles(child)):
                mount(child)
            elif link:
                a.extend(["--symlink", os.readlink(child), child])
            else:
                a.extend(["--bind", child, child])
        a.extend(["--remount-ro", p])
    # Do this before control-socket hiding: ancestor binds must never undo a deny mount.
    pins = set()
    for root in roots:
        p = os.path.dirname(root)
        while p != os.path.dirname(p):
            # bwrap cannot mount on an absolute symlink (~/.nix-profile). The view below holds an alias read-only; its
            # resolved folders are pinned through the resolved root (service_paths lists both).
            if os.path.isdir(p) and visible(p) and _real(p) == p:
                pins.add(p)
            p = os.path.dirname(p)
    for p in sorted(pins, key=lambda p: (p.count(os.sep), p)):
        a.extend(["--bind", p, p])
    for p in views:
        mount(p)
    for p in roots:
        if not any(_under(p, view) for view in views):
            mount(p)
    return a


def _tmp_hidden(runtime) -> list[str]:
    hidden = [d for d in ("/tmp", "/var/tmp") if os.path.isdir(d)]
    for rt in (runtime, f"/run/user/{os.getuid()}"):    # also when XDG_RUNTIME_DIR is not set (a bare service / ssh)
        if rt and os.path.isdir(rt) and _real(rt) not in hidden:
            hidden.append(_real(rt))
    return hidden


def guard_parts(st, home: str, environ=None, workdir: str | None = None, allow_docker: bool = False, mac: bool = False,
                visible=lambda p: True, uid: int | None = None, service: bool = True) -> dict:
    """ONE list (#428 round 2, Info2): what the fence hides or makes read-only besides the temp dirs — bwrap_argv mounts it,
    host_write_refusal refuses serve's host writes into it. Paths: root / perm / prefs / other real; ro joined (not resolved)."""
    from .preferences import path as preferences_path
    return {"root": _real(str(st.root)), "perm": _real(str(st.perm_dir)), "prefs": _real(str(preferences_path().parent)),
            "other": other_states(st, home), "ro": [os.path.join(home, r) for r in _RO_FILES + (_MAC_RO if mac else ())],
            "service": service_roots(home, environ, visible) if service else [],
            "control": control_dirs(home, environ, allow_docker, workdir, mac=True if mac else None, uid=uid)}


def _ident(p):
    try:
        s = os.stat(p)
    except (OSError, ValueError):
        return None
    return s.st_dev, s.st_ino


def host_write_refusal(st, path: str, home: str | None = None, environ=None, fold: bool | None = None) -> str | None:
    """#428: serve writes for the Agent (a plaza request) only where the Agent's own fence would let it write: never inside
    guard_parts or a temp / runtime dir (unless under HOME, which the fence binds back). Round 2 (new-H1): compared by
    identity — every existing ancestor of `path` is stat-ed against the (st_dev, st_ino) of each guarded path, so a case /
    Unicode variant (APFS, ext4 casefold) or another name for the same folder is refused too. → "guarded" | "temp" | None."""
    env = os.environ if environ is None else environ
    home = _real(home or os.path.expanduser("~"))
    g = guard_parts(st, home, env, mac=sys.platform == "darwin")
    guarded = [g["root"], g["perm"], g["prefs"], *g["other"], *g["ro"], *g["service"], *g["control"]]
    tmp = _tmp_hidden(env.get("XDG_RUNTIME_DIR", ""))
    import unicodedata
    fold = sys.platform == "darwin" if fold is None else fold
    norm = (lambda x: unicodedata.normalize("NFC", x).casefold()) if fold else (lambda x: x)
    if any(_under(norm(path), norm(_real(x))) for x in guarded):
        return "guarded"
    if any(_under(path, d) for d in tmp) and not _under(path, home):
        return "temp"
    gid, tid, hid = ({i for x in xs if (i := _ident(x))} for xs in (guarded, tmp, [home]))
    p, in_home = path, False
    while True:
        i = _ident(p)
        if i in gid:
            return "guarded"
        in_home = in_home or i in hid
        if i in tid and not in_home:
            return "temp"
        if p == os.path.dirname(p):
            return None
        p = os.path.dirname(p)


_DEV_OWN = frozenset(("pts", "ptmx", "tty", "console", "null", "zero", "full", "random", "urandom", "fd", "stdin", "stdout",
                      "stderr", "core", "shm"))
PRIVATE_DEV = [True]     # problem(): False when this kernel / bwrap cannot mount a devpts instance (then the old --dev-bind)


def dev_args(dev: str = "/dev") -> list[str]:
    if not PRIVATE_DEV[0]:
        return []
    a = ["--dev", "/dev"]
    try:
        names = sorted(os.listdir(dev))
    except OSError:
        return a
    import re
    for n in names:
        # virtual consoles and their screen memory (tty1…, vcs*) stay out too: someone logged in there owns them;
        # w2-sec L-7: so do keyboards / mice / HID (input/, uinput, hidraw*, hiddev*): reading them is a keylogger, uinput
        # types into the owner's desktop
        if n in _DEV_OWN or re.fullmatch(r"tty\d+|vcs[au]?\d*|input|uinput|hidraw\d*|hiddev\d*", n):
            continue
        p = os.path.join(dev, n)
        if os.path.islink(p):
            try:
                a += ["--symlink", os.readlink(p), "/dev/" + n]
            except OSError:
                pass
        else:
            a += ["--dev-bind-try", p, "/dev/" + n]
    return a


SHARED_PROC = [False]
PROC_MOUNT_ERROR = re.compile(rb"(?m)^bwrap: Can't mount proc on /newroot/proc: ")
_PROBE_LOCK = threading.RLock()
_SHARED_CHECK = r"""
import os, sys
root, keep, outer = sys.argv[1], set(sys.argv[2].split("/")), sys.argv[3]
opts = set(sys.argv[4:])
bad = []
try:
    if set(os.listdir(root)) - keep:
        bad.append("state")
except FileNotFoundError:
    if "absent-ok" not in opts:
        bad.append("state")
except OSError:
    bad.append("state")
if "noproc" in opts:      # no /proc at all inside: nothing of the outside to read; the witness cannot be signalled
    if os.path.exists("/proc/self") or os.path.exists("/proc/" + outer):
        bad.append("proc")
    try:
        os.kill(int(outer), 0)
        bad.append("signal")
    except OSError:
        pass
else:
    if not os.path.isdir("/proc/" + outer):
        bad.append("witness")
    if os.getpid() == int(os.readlink("/proc/self")):
        bad.append("pidns")
    for leaf in ("environ", "mem", "maps", "ns/mnt"):
        try:
            os.close(os.open("/proc/%s/%s" % (outer, leaf), os.O_RDONLY))
            bad.append(leaf)
        except OSError:
            pass
    for leaf in ("root", "cwd"):
        try:
            os.listdir("/proc/%s/%s/" % (outer, leaf))
            bad.append(leaf)
        except OSError:
            pass
    try:
        os.readlink("/proc/%s/fd/0" % outer)
        bad.append("fd")
    except OSError:
        pass
    try:
        import signal
        signal.pidfd_send_signal(os.open("/proc/" + outer, os.O_RDONLY | os.O_DIRECTORY), 0)
        bad.append("signal")
    except (OSError, AttributeError):
        pass
if "nouserns" in opts:
    try:
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.syscall(435, 0, 0) != -1 or ctypes.get_errno() != 38:
            bad.append("clone3")
    except (OSError, AttributeError, ImportError):
        bad.append("clone3")
    try:
        os.unshare(os.CLONE_NEWUSER)
        bad.append("userns")
    except OSError:
        pass
    except AttributeError:
        bad.append("userns")
print(",".join(bad))
sys.exit(3 if bad else 0)
"""


def shared_proc_allowed() -> bool:
    if sys.platform != "linux":
        return False
    try:
        from . import olares_supervisor
        return bool(olares_supervisor.enabled())
    except Exception:  # noqa: BLE001 - no Olares image → no shared-proc
        return False


def _shared_check(run, root: str, keep, opts=()) -> tuple[bool, str]:
    """Runs _SHARED_CHECK through `run(args)` (one sandbox's exact argv + the check's arguments) against a plain dumpable
    child of serve as the witness outside; (passed, why)."""
    witness = None
    try:
        witness = subprocess.Popen(["sleep", "30"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, env={"PATH": "/usr/bin:/bin", "AGENTJ_FENCE_WITNESS": "1"})
        os.close(os.open(f"/proc/{witness.pid}/environ", os.O_RDONLY))    # positive control: readable from here
        r = run([root, "/".join(sorted(keep)), str(witness.pid), *opts])
        if r.returncode == 0:
            return True, ""
        out = r.stdout.decode(errors="replace") if isinstance(r.stdout, bytes) else str(r.stdout or "")
        return False, out.strip()[:80] or f"rc={r.returncode}"
    except Exception:  # noqa: BLE001 - any failure of the check refuses shared-proc
        return False, "check_failed"
    finally:
        if witness is not None:
            witness.kill()
            witness.wait()


def shared_proc_check(st, workdir: str) -> bool:
    try:
        root = _real(str(st.root))
        keep = {os.path.relpath(p, root).split(os.sep)[0] for p in [_real(str(st.perm_dir)), *plaza_python_dirs(st, root)]}
        run = lambda args: subprocess.run(bwrap_argv(st, workdir) + [sys.executable, "-I", "-S", "-c", _SHARED_CHECK, *args],  # noqa: E731
                                          capture_output=True, timeout=10, env=launch_environment())
        ok, why = _shared_check(run, root, keep)
    except Exception:  # noqa: BLE001 - any failure of the check refuses shared-proc
        ok, why = False, "check_failed"
    if not ok:
        st.log("fence_shared_proc", result="refused", why=why)
    return ok


FRESH_PROC = ("--proc", "/proc")
SHARED_PROC_BIND = ("--ro-bind", "/proc", "/proc")    # sandboxes whose root is not the host /: bring the container /proc
SANDBOX_PYTHON = "/usr/bin/python3"
_SANDBOX_PROC: dict[str, tuple[str, ...]] = {}
_SANDBOX_LOCK = threading.Lock()


def sandbox_proc(name: str, start, shared=SHARED_PROC_BIND, *, nouserns: bool = False, noproc: bool = False) -> list[str]:
    """The /proc arguments for sandbox `name`: `--proc /proc` everywhere, except on the Olares image when bwrap itself
    reports `Can't mount proc on /newroot/proc` for this sandbox — then `shared` (the container /proc), only after the
    shared-proc check passed through this sandbox's own argv. `start(proc_args, command)` starts the sandbox with those
    /proc arguments and that command and returns a CompletedProcess. `nouserns`: the check also needs nested user
    namespaces refused (seat workflow: seccomp in place of --disable-userns). `noproc`: `shared` gives no /proc at all
    (sandboxes whose output can leave the host must not see outer command lines); the check then proves /proc absent and
    the witness unsignallable instead of reading it. Any failure keeps `--proc /proc` (the
    sandbox then fails closed as before). Cached per name for the life of the process."""
    if not shared_proc_allowed():
        return list(FRESH_PROC)
    got = _SANDBOX_PROC.get(name)
    if got is None:
        with _SANDBOX_LOCK:
            got = _SANDBOX_PROC.get(name)
            if got is None:
                got = _SANDBOX_PROC[name] = _sandbox_proc(start, tuple(shared), nouserns, noproc)
    return list(got)


def _sandbox_proc(start, shared: tuple[str, ...], nouserns: bool, noproc: bool = False) -> tuple[str, ...]:
    py = SANDBOX_PYTHON
    try:
        r = start(list(FRESH_PROC), [py, "-I", "-S", "-c", "pass"])
        if r.returncode == 0 or not PROC_MOUNT_ERROR.search(r.stderr if isinstance(r.stderr, bytes) else b""):
            return FRESH_PROC
        from .state import state_dir
        root = _real(str(state_dir()))
    except Exception:  # noqa: BLE001 - no answer → the old --proc (fails closed)
        return FRESH_PROC
    opts = ("absent-ok", *(("nouserns",) if nouserns else ()), *(("noproc",) if noproc else ()))
    ok, _ = _shared_check(lambda args: start(list(shared), [py, "-I", "-S", "-c", _SHARED_CHECK, *args]), root, (), opts)
    return shared if ok else FRESH_PROC


def userns_seccomp(machine: str | None = None) -> bytes | None:
    """Classic-BPF seccomp program (bwrap --seccomp) refusing new user namespaces: unshare / clone with CLONE_NEWUSER →
    EPERM, clone3 → ENOSYS (its flags sit in memory; libc falls back to clone), any other ABI (x32, i386) → ENOSYS.
    For the seat workflow under shared-proc, where --disable-userns cannot write the read-only /proc/sys. None on an
    architecture without a table here (the caller then refuses)."""
    import platform
    import struct
    table = {"x86_64": (0xC000003E, (272, 56), True), "aarch64": (0xC00000B7, (97, 220), False)}
    arch, nrs, x32 = table.get(machine or platform.machine(), (None, (), False))
    if arch is None:
        return None
    ld, jeq, jge, jset, ret = 0x20, 0x15, 0x35, 0x45, 0x06
    allow, eperm, enosys = 0x7FFF0000, 0x00050000 | 1, 0x00050000 | 38
    prog = [("ld", 4), ("jeq", arch, None, "foreign"), ("ld", 0)]
    if x32:
        prog.append(("jge", 0x40000000, "foreign", None))
    prog += [("jeq", 435, "enosys", None), *[("jeq", n, "flags", None) for n in nrs], ("ret", allow),
             ("label", "flags"), ("ld", 16), ("jset", 0x10000000, "eperm", None), ("ret", allow),
             ("label", "eperm"), ("ret", eperm), ("label", "enosys"), ("ret", enosys), ("label", "foreign"), ("ret", enosys)]
    labels, i = {}, 0
    for ins in prog:
        if ins[0] == "label":
            labels[ins[1]] = i
        else:
            i += 1
    out, i = b"", 0
    for ins in prog:
        if ins[0] == "label":
            continue
        op = ins[0]
        if op in ("ld", "ret"):
            out += struct.pack("=HBBI", ld if op == "ld" else ret, 0, 0, ins[1])
        else:
            off = lambda t: 0 if t is None else labels[t] - i - 1  # noqa: E731
            out += struct.pack("=HBBI", {"jeq": jeq, "jge": jge, "jset": jset}[op], off(ins[2]), off(ins[3]), ins[1])
        i += 1
    return out


def plaza_python_dirs(st, root: str) -> list[str]:
    """GAP-0305-1 (ADR-0305-plaza-python): exactly the folders the plaza self-check showed — each installed package's
    `<state>/plaza/python/envs/<key>` and the one `interpreters/cpython-3.N.P-…` folder it uses (plaza_python.fence_dirs
    checks both) — never cache / home / .lock or the whole python folder; real paths inside the state root only."""
    try:
        from .plaza_python import fence_dirs
        dirs = fence_dirs(st)
    except Exception:  # noqa: BLE001 - the fence never fails on plaza state
        return []
    return [d for d in dirs if isinstance(d, str) and d == _real(d) and _under(d, root) and d != root and os.path.isdir(d)]


def _parents(p: str) -> list[str]:
    out = []
    while os.path.dirname(p) != p:
        p = os.path.dirname(p)
        out.append(p)
    return out


# SECURITY-1205: a fenced Agent can write ~/.local/bin etc. serve runs programs only from root-owned system folders; the
# owner's PATH is only for Agents. SECURE programs: exe() checks file + every parent, refuses, never falls back to PATH.
SYS_DIRS = ("/usr/bin", "/bin", "/usr/sbin", "/sbin", "/run/wrappers/bin", "/run/current-system/sw/bin")
PATHS = {}   # "owner": the PATH serve started with; "serve": the system-only PATH it uses itself


class Untrusted(OSError):
    pass


def _root_owned(path: str) -> bool:
    try:
        info = os.stat(path)
    except OSError:
        return False
    return info.st_uid == 0 and (not info.st_mode & 0o022 or stat.S_ISDIR(info.st_mode) and info.st_mode & stat.S_ISVTX)


def _chain(p: str) -> bool:
    while p != "/" and _root_owned(p):
        p = os.path.dirname(p)
    return p == "/" and _root_owned(p)


def trusted(path) -> bool:
    a = q = os.path.abspath(path)
    while True:                                   # a link on the way must be root's own (not one in a sticky folder)
        try:
            if os.path.islink(q) and os.lstat(q).st_uid:
                return False
        except OSError:
            return False
        if q == "/":
            return _chain(os.path.realpath(a)) and _chain(os.path.dirname(a))
        q = os.path.dirname(q)


def exe(name: str, override: str = "") -> str:
    p = override and os.environ.get(override) or shutil.which(name, path=os.pathsep.join(SYS_DIRS))
    r = os.path.realpath(p) if p and os.path.isabs(p) else ""
    if r and os.path.isfile(r) and _chain(r) and trusted(p):   # the resolved file is what runs: no link left to swap
        return r
    raise Untrusted(f"untrusted_program: {name}")


def bwrap_exe() -> str | None:
    try:
        return exe("bwrap")
    except Untrusted:
        return None


_CTL = re.compile(r"(?:AGENTJ(?:ARVIS)?_|LD_|DYLD_|GIT_|PYTHON)\w*|BASH_ENV|ENV|NODE_OPTIONS|GCONV_PATH|HOME|"
                  r"OPENSSL_(?:CONF|MODULES|ENGINES)")
_ENV_DONE = []


def _by_manager() -> bool:
    try:
        with open(f"/proc/{os.getppid()}/comm") as f:
            return (os.environ.get("SYSTEMD_EXEC_PID") == str(os.getpid()) and f.read() == "systemd\n"
                    and os.stat(f"/proc/{os.getppid()}").st_uid == os.getuid())
    except OSError:
        return False


def _unit() -> str:
    with open("/proc/self/cgroup") as f:
        return f.read().strip().rsplit("/", 1)[-1]


def harden_env() -> None:
    if _ENV_DONE or sys.platform != "linux" or not _by_manager():
        return
    import pwd
    import shlex
    uid, unit, own = os.getuid(), _unit(), set()
    try:
        r = subprocess.run([exe("systemctl"), "--user", "show", unit, "-p", "Id,LoadState,Environment,EnvironmentFiles,ExecStart"],
                           env={"PATH": sys_path(), "LANG": "C", "XDG_RUNTIME_DIR": f"/run/user/{uid}"},
                           capture_output=True, text=True, timeout=20)
        lines = r.stdout.splitlines()
        if r.returncode or not {"Id=" + unit, "LoadState=loaded"} <= set(lines):
            raise ValueError
        for x in lines:
            k, _, v = x.partition("=")
            if k == "Environment":
                own |= {w.split("=", 1)[0] for w in shlex.split(v)}
            elif k == "ExecStart":
                m = re.match(r"\{ path=/(?:usr/)?bin/env ; argv\[\]=\S+ (.*?) ; [^{}]*? pid=(\d+) ;", v)
                for w in m[1].split(" ") if m and m[2] == str(os.getpid()) else ():
                    if not re.fullmatch(r"[A-Za-z_]\w*=.*", w):
                        break
                    own.add(w.split("=", 1)[0])
            elif k == "EnvironmentFiles" and os.path.isfile(v := v.rsplit(" (ignore_errors=", 1)[0]):
                with open(v, errors="replace") as f:
                    own |= set(re.findall(r"(?m)^[ \t]*(?:export[ \t]+)?([A-Za-z_]\w*)[ \t]*=", f.read(1 << 20)))
        h = pwd.getpwuid(uid).pw_dir
    except (ValueError, KeyError, subprocess.SubprocessError):
        raise Untrusted("unit_environment_unknown") from None
    drop = sorted(k for k in os.environ if k not in own and _CTL.fullmatch(k) and not (k == "HOME" and os.environ[k] == h))
    for k in drop:
        del os.environ[k]
    if drop:
        print("agentj: ignored inherited " + " ".join(drop), file=sys.stderr)
    os.environ.setdefault("HOME", h)
    _ENV_DONE.append(1)


def harden_path() -> None:
    harden_env()
    if "owner" not in PATHS:
        owner = os.environ.get("AGENTJ_OWNER_PATH") or os.environ.get("PATH", os.defpath)
        PATHS.update(owner=owner, serve=sys_path())
        os.environ.update(PATH=PATHS["serve"], AGENTJ_OWNER_PATH=owner)


def serving() -> bool:
    return bool(PATHS) or "AGENTJ_OWNER_PATH" in os.environ


LIVE = [None]   # 0311 (F7): weak reference to this process's serving Host


def isolation_off() -> bool:
    """0311: the owner's committed main-Agent choice says off (an Agent need not be configured). Only a valid choice
    record counts — nothing is derived from older state, no record → on (F2). Inside serve the Host's committed
    in-memory value has to say off as well: a record written behind a running host opens nothing (F7)."""
    from . import isolation, preferences
    from .state import State
    st = State()
    stored = isolation.choice(st)
    host = LIVE[0] and LIVE[0]()
    return (stored is not None and stored["value"] is False
            and (host is None or host.st.root != st.root or preferences.get(host.preferences, isolation.KEY, True) is False))


def sys_path() -> str:
    return os.pathsep.join(d for d in SYS_DIRS if os.path.isdir(d) and trusted(d))


def sysexe(name: str) -> str:
    return exe(name) if serving() else name


def syswhich(name: str) -> str | None:
    try:
        return exe(name) if serving() else shutil.which(name)
    except Untrusted:
        return None


SECURE = frozenset(("sudo", "bwrap", "systemctl", "systemd-run", "busctl", "loginctl", "ps"))


def sysargv(argv: list) -> list:
    return [sysexe(argv[0]), *argv[1:]] if argv and argv[0] in SECURE else argv


def gated() -> bool:
    """serve and its children outside the fence (an owner terminal and a fenced `agentj` run programs as they are)."""
    return serving() and (bool(PATHS) or not inside())


def unfenced_ok(path) -> bool:
    """Audit 1205 B1: only root's own binaries (not scripts) run unfenced. R3-2: trust first, then a no-follow,
    non-blocking open of a regular file (a planted FIFO must not hang detection)."""
    if not gated():
        return True
    if not (os.path.isabs(path) and trusted(path)):
        return False
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except OSError:
        return False
    try:
        return stat.S_ISREG(os.fstat(fd).st_mode) and os.read(fd, 2) != b"#!"
    except OSError:
        return False
    finally:
        os.close(fd)


def slot_dir(st, slot) -> str | None:
    """0311 N3: the ONE Codex account slot serve is working on, `<state>/accounts/codex/<8 hex>`: this user's real
    directory, reached through no link. Anything else → None (nothing is lent to the fence)."""
    try:
        p = os.path.abspath(str(slot))
        r, name, info = os.path.realpath(p), os.path.basename(p), os.lstat(p)
        if (re.fullmatch(r"[0-9a-f]{8}", name) and r == os.path.join(_real(str(st.root)), "accounts", "codex", name)
                and stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()):
            return r
    except (OSError, ValueError, TypeError):
        pass
    return None


def unfenced(argv, workdir=None, slot=None, config=False):
    """slot: 0311 N3 — a fenced run gets that one account slot read-write (slot_dir); the rest of the state stays empty.
    config: 1205 F2 — the program loads plugins / project config from folders a fenced Agent can write (OpenCode walks up
    from its working folder): serve runs it fenced even when the binary is root's own.
    A one-off run in a workdir that is /tmp itself only needs that path: empty_tmp (bwrap_argv). An Agent (wrap) is still refused."""
    from .state import State
    a = argv[0]
    r = os.path.realpath(a) if os.path.isabs(a) else a   # R3-1: resolved once; that file is checked and run
    if not gated() or not config and unfenced_ok(r) and trusted(a) or isolation_off():
        return [r, *argv[1:]]
    return wrap(State(), list(argv), str(workdir or os.path.expanduser("~")), slot=slot, empty_tmp=True)


def owner_path(env=None) -> str:
    p = (os.environ if env is None else env).get("PATH", "")
    owner, mine = PATHS.get("owner") or os.environ.get("AGENTJ_OWNER_PATH"), PATHS.get("serve") or sys_path()
    return p.replace(mine, owner) if owner and mine and p else p


# Runs inside, before the program: bwrap creates a missing mount point (on the host's disk), mount(2) never.
_COVER = r"""
import contextlib,ctypes,os,sys
c=ctypes.CDLL(None,use_errno=True)
u,g,a=os.getuid(),os.getgid(),sys.argv[1:]
if u:
    c.unshare(0x10020000)
    for f,v in("setgroups","deny"),("uid_map",f"{u} {u} 1"),("gid_map",f"{g} {g} 1"):open("/proc/self/"+f,"w").write(v)
    for n in range(64):c.prctl(24,n,0,0,0)
while a[0]!="--chdir":
    s=b"tmpfs"if a.pop(0)=="--tmpfs"else a.pop(0).encode()
    if c.mount(s,os.fsencode(a.pop(0)),s,4096*(s!=b"tmpfs"),None)and ctypes.get_errno()not in(2,20):sys.exit("cover")
os.chdir(a[1])
os.environ["PWD"]=os.getcwd()
for n in 13,25:c.signal(n,0)
for f in os.listdir("/proc/self/fd"):
    with contextlib.suppress(OSError):
        if os.path.samestat(os.stat(int(f)),os.stat(sys.executable)):os.set_inheritable(int(f),False)
a=[*map(os.fsencode,a[3:])]
c.execvp(a[0],(ctypes.c_char_p*(len(a)+1))(*a))   # as bwrap does: a script without "#!" runs
sys.exit("execvp: "+os.strerror(ctypes.get_errno()))
"""
_COVERS = set()


def _cover(st, a, ops):
    key = PRIVATE_DEV[0], SHARED_PROC[0]
    def inside(ops):
        return [*a, sys.executable, "-ISc", _COVER, *ops, "--chdir", ".", "--"]
    new = inside(ops)
    if key not in _COVERS:      # /dev/null is always there: were every socket gone by now, the check would prove nothing
        check = inside(["--ro-bind", "/dev/null", "/dev/null", *ops])
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            if not subprocess.run(check + ["true"], capture_output=True, timeout=10).returncode:
                _COVERS.add(key)
    if key in _COVERS:
        return new
    st.log("fence_cover", result="unavailable")   # no nested user namespace: bwrap covers
    return a[:-3] + ops + a[-3:]


def bwrap_argv(st, workdir: str, home: str | None = None, runtime: str | None = None, allow_docker: bool = False,
               environ=None, slot=None, empty_tmp=False) -> list[str]:
    """documentation/notes/P591-FENCE-REFERENCE.md.
    empty_tmp: a workdir that IS a hidden folder (/tmp) is entered as the fence's own empty one."""
    env = os.environ if environ is None else environ
    home = _real(home or os.path.expanduser("~"))
    runtime = runtime if runtime is not None else env.get("XDG_RUNTIME_DIR", "")
    root, perm, work = _real(str(st.root)), _real(str(st.perm_dir)), _real(workdir)
    from .preferences import path as preferences_path
    prefs = _real(str(preferences_path().parent))
    olares = shared_proc_allowed()
    a = [exe("bwrap"), "--dev-bind", "/", "/", "--unshare-pid", "--as-pid-1",
         *([] if SHARED_PROC[0] and olares else ["--proc", "/proc"]), "--die-with-parent", "--new-session", *dev_args()]
    hidden = _tmp_hidden(runtime)
    for d in hidden:
        a += ["--tmpfs", d]
    shown = (home,) if empty_tmp and any(_real(d) == work for d in hidden) else (home, work)
    back = [p for p in shown if any(_under(p, d) for d in hidden)]   # a HOME or folder under /tmp (tests)
    for p in sorted(set(back), key=len):
        a += ["--bind", p, p]
    visible = lambda p: not any(_under(p, d) for d in hidden) or any(_under(p, b) for b in back)  # noqa: E731
    for d in env_dirs(home, env):
        if os.path.isdir(os.path.dirname(d)) and visible(d):
            os.makedirs(d, exist_ok=True)
    g = guard_parts(st, home, env, work, allow_docker, visible=visible)    # the same list host_write_refusal refuses
    for p in g["ro"]:
        if visible(p):
            if _real(p) != p:
                raise OSError(f"fence: {p} is a symbolic link")
            try:
                os.path.lexists(p) or _placeholder(p, home)
            except OSError as e:
                if e.errno not in (1, 13, 30):   # not ours / read-only file system
                    raise
    ro = [p for p in g["ro"] if os.path.lexists(p) and visible(_real(p))]
    code = code_paths()  # F14: bind back writable when installed under private /tmp.
    locked = [t for t in ro_trees(home, env) if visible(t)]   # #455 F3 B: harness trees + installed agentj, read-only
    n = len(a)
    from .hooks import owner_secret_paths
    secrets = owner_secret_paths(root, home)
    for d in ancestors([_real(p) for p in ro + secrets] + code + locked + [root, prefs]):   # pinned: cannot be renamed away (still writable inside)
        if visible(d):
            a += ["--bind", d, d]
    for p in code:
        a += ["--bind", p, p]
    a += service_mounts(home, env, visible)
    for h in hidden:   # pins stay, hide again
        if any(a[k] == "--bind" and _under(h, a[k + 2]) for k in range(n, len(a) - 2)):
            a += ["--tmpfs", h] + [x for b in back if _under(b, h) for x in ("--bind", b, b)]
    for p in ro + locked:         # after service_mounts (its pins and views bind HOME and its children back)
        a += ["--ro-bind", p, p]
    # other programs' control sockets (G-A56): whole folders become an empty tmpfs, single sockets a read-only /dev/null
    dirs = [d for d in g["control"] if os.path.isdir(d) and visible(d) and not _under(d, root)]
    for d in dirs:
        a += ["--tmpfs", d]
    socks = [p for p in control_sockets(env, allow_docker)
             if visible(p) and not _under(p, root) and not any(_under(p, d) for d in dirs)]
    states = sorted({d for d in (_foreign_state(p, root, home, work) for p in socks) if d}, key=len)
    ops = []
    for d in states:
        if not any(_under(d, o) for o in states if o != d):
            ops += ["--tmpfs", d]
    socks = [p for p in socks if not any(_under(p, d) for d in states)]
    for p in socks[:MAX_SOCKETS]:
        ops += ["--ro-bind", "/dev/null", p]
    for p in secrets:
        if os.path.isfile(p) and not os.path.islink(p) and visible(p):
            a += ["--ro-bind", "/dev/null", p]
    for d in g["other"]:     # a second (old) state directory: hidden whole; the legacy symlink resolves to root
        if visible(d):
            a += ["--tmpfs", d]
    if os.path.isdir(prefs) and visible(prefs):
        a += ["--tmpfs", prefs]
    try:                         # V1: serve makes it only with a configured Agent; a fenced probe before that needs it too
        os.mkdir(st.perm_dir, 0o700)
    except (FileExistsError, FileNotFoundError):
        pass
    a += ["--tmpfs", root, "--bind", perm, perm]
    slot = slot and slot_dir(st, slot)
    if slot:                                   # 0311 N3: only this bwrap (one login / check / read) sees that one slot
        a += ["--bind", slot, slot]
    for d in plaza_python_dirs(st, root):      # GAP-0305-1: after the state's tmpfs, read-only (the host's uv runs that python)
        a += ["--ro-bind", d, d]
    for k in hide_env(env, allow_docker):
        a += ["--unsetenv", k]
    a += ["--setenv", FENCED_ENV, "1", "--chdir", work, "--"]
    _check_order(a[:-3] + ops, back, hidden)
    return _cover(st, a, ops) if ops else a


def assistant_argv(argv: list[str], workdir: str, home: str) -> list[str]:
    """Default assistant only: keep the fence's hidden views, narrow every host bind.

    The fresh scratch HOME is the only writable host tree; tmpfs mounts remain
    private. Socket connections still work through a read-only agentperm mount.
    """
    h, work = _real(home), _real(workdir)
    if h == _real('~') or not _under(work, h) or work == h:
        raise ValueError('invalid assistant workspace')
    a = list(argv)
    if sys.platform == 'darwin':
        if a[:2] != [SANDBOX_EXEC, '-p']:
            raise ValueError('assistant requires isolation')
        a[2] += '(deny file-write* (require-not (subpath (param "ASSISTANT_HOME"))))\n'
        a[3:3] = ['-D', 'ASSISTANT_HOME=' + h]
        return a
    if '--' not in a or a[1:4] != ['--dev-bind', '/', '/']:
        raise ValueError('assistant requires isolation')
    # Reuse ALL existing redactions and readonly mounts, including code under
    # /tmp. No ordinary host bind (root, checkout, HOME, agentperm) stays writable.
    i = 0
    while i < len(a) and a[i] != '--':
        op = a[i]
        if op == '--bind' or op == '--dev-bind' and a[i + 1:i + 3] == ['/', '/']:
            a[i] = '--ro-bind'
        i += 3 if op in ('--bind', '--ro-bind', '--dev-bind', '--dev-bind-try', '--setenv', '--symlink') else 1
    at = a.index('--')
    a[at:at] = ['--bind', h, h]
    return a


def _check_order(a, back, hidden=()) -> None:
    t, r, i, rev = [], [], 0, set()
    views = {v for k, v in enumerate(a[1:]) if a[k] == "--remount-ro" and not any(_under(h, v) for h in hidden)}
    while i < len(a):
        x, b = a[i], None
        if x == "--":
            break
        if x == "--tmpfs":
            t.append(a[i + 1])
            rev = {h for h in rev if not _under(h, a[i + 1])}
        elif b := re.fullmatch(r"--(dev-|ro-)?bind(-try)?", x):
            s, d = a[i + 1], a[i + 2]
            rev |= {h for h in t if _under(h, d)}
            if any(s != d and _under(s, h) and h not in views and not any(_under(s, b) for b in back) for h in t) or \
                    "ro-" not in x and any(_under(q, d) for q in r):
                raise OSError("fence mount order")
            r += [d] if "ro-" in x else []
        i += 3 if b or x in ("--setenv", "--symlink") else 1
    if rev:
        raise OSError("fence mount order")


def _in(d, f):
    fd = os.open(d, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    m = os.fstat(fd)
    try:
        try:
            f(fd)
        except PermissionError:
            if m.st_uid != os.getuid():
                raise
            os.fchmod(fd, m.st_mode | 0o700)
            try:
                f(fd)
            finally:
                os.fchmod(fd, m.st_mode & 0o7777)
    except FileExistsError:
        pass
    finally:
        os.close(fd)


def _placeholder(p, home):
    d, n = os.path.split(p)
    if not os.path.lexists(d):
        _in(home, lambda fd: os.mkdir(os.path.basename(d), 0o700, dir_fd=fd))
    _in(d, lambda fd: os.close(os.open(n, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)))


SANDBOX_EXEC = "/usr/bin/sandbox-exec"
_MAC_RO = (".ssh/environment",)   # plus _RO_FILES (~/.ssh/environment is read by sshd only when PermitUserEnvironment)
_LAUNCHD_SOCKETS = r"^/private/tmp/com\.apple\.launchd\.[^/]+/"   # ssh-agent (SSH_AUTH_SOCK) and other launchd sockets
# VS Code's CLI IPC and kitty's remote control in the shared per-user temp folders (paths with a random part: a regex)
_MAC_TMP_SOCKETS = r"^/private/(tmp|var/folders/[^/]+/[^/]+/T)/(vscode-ipc-|vscode-git-|kitty|com[.]citrolabs[.]ego[.]lite[.])"


def sbpl_profile(st, workdir: str, home: str | None = None, uid: int | None = None, allow_docker: bool = False,
                 environ=None, slot=None) -> tuple[str, dict]:
    """Developer reference: documentation/notes/P591-FENCE-REFERENCE.md."""
    home = _real(home or os.path.expanduser("~"))
    uid = os.getuid() if uid is None else uid
    from .preferences import path as preferences_path
    params = {"PREFERENCES": _real(str(preferences_path().parent)), "STATE": _real(str(st.root)), "PERM": _real(str(st.perm_dir)), "TMUX": f"/private/tmp/tmux-{uid}"}
    g = guard_parts(st, home, environ, workdir, allow_docker, mac=True, uid=uid, service=False)
    alt = list(dict.fromkeys(g["other"] + [p for p in state_aliases(st, home) if p != params["STATE"]]))
    for i, p in enumerate(alt):
        params[f"STATE_ALT_{i}"] = p
    ro = [_real(p) if os.path.lexists(p) else p for p in g["ro"]]   # a start-up file that does not exist yet stays protected
    ro = list(dict.fromkeys(ro))
    for i, p in enumerate(ro):
        params[f"RO_{i}"] = p
    pin = ancestors(ro + [params["STATE"], params["PREFERENCES"]])
    for i, p in enumerate(pin):
        params[f"PIN_{i}"] = p
    n_ro = len(ro)
    py = plaza_python_dirs(st, params["STATE"])         # GAP-0305-1: read + exec only (writes stay denied by rule 1)
    for i, p in enumerate(py):
        params[f"PYEX_{i}"] = p
    up = sorted({x for p in py for x in _parents(p) if _under(x, params["STATE"])} - set(py))   # lookups only (metadata)
    for i, p in enumerate(up):
        params[f"PYUP_{i}"] = p
    slot = slot and slot_dir(st, slot)         # 0311 N3: that one account slot (read-write); its parents: lookups only
    if slot:
        params.update(SLOT=slot, SLOT_UP=os.path.dirname(slot), SLOT_UP2=os.path.dirname(os.path.dirname(slot)))
    from .browser_ego import MAC_APP
    params["EGO_APP"] = _real(str(MAC_APP))
    ctl = g["control"]   # absent ones too: a server may start later
    for i, p in enumerate(ctl):
        params[f"CTL_{i}"] = p
    lines = [
        "(version 1)",
        "(allow default)",
        '(deny file-read* file-write* (subpath (param "PREFERENCES")))',
        ";; 1. the host's state directory: invisible and unconnectable, except the permission tool's folder",
        '(deny file-read* file-write* (subpath (param "STATE")))',
        '(deny network-outbound (remote unix-socket (subpath (param "STATE"))))',
        *[r for i in range(len(alt)) for r in (f'(deny file-read* file-write* (subpath (param "STATE_ALT_{i}")))',
                                               f'(deny network-outbound (remote unix-socket (subpath (param "STATE_ALT_{i}"))))')],
        '(allow file-read* file-write* (subpath (param "PERM")))',
        '(allow network-outbound (remote unix-socket (subpath (param "PERM"))))',
        *(['(allow file-read* file-write* (subpath (param "SLOT")))',
           '(allow file-read-metadata (literal (param "SLOT_UP")) (literal (param "SLOT_UP2")))'] if slot else []),
        *([] if not py else [";; 1b. the plaza Python Agent J prepared (ADR-0305): read and run, never write (the host's uv runs it)",
                             "(allow file-read* process-exec" + "".join(f' (subpath (param "PYEX_{i}"))' for i in range(len(py))) + ")"]
          + (["(allow file-read-metadata" + "".join(f' (literal (param "PYUP_{i}"))' for i in range(len(up))) + ")"] if up else [])),
        ";; 2. credential files (authorized_keys, .Xauthority, .ssh/environment): read-only (also when absent)",
        "(deny file-write*",
        *[f'  (subpath (param "RO_{i}"))' for i in range(n_ro)],
        ")",
        ";; ... and the directories above them cannot be renamed away (creating files inside them stays allowed)",
        "(deny file-write*",
        *[f'  (literal (param "PIN_{i}"))' for i in range(len(pin))],
        ")",
        ";; 3. agentj's processes (and every other process outside this sandbox): no signals, no process information",
        "(deny signal)",
        "(allow signal (target same-sandbox))",
        "(deny process-info*)",
        "(allow process-info* (target same-sandbox))",
        ";; 4. other sessions' terminals and apps (launchd jobs are the Agent's own to manage, F14)",
        "(deny appleevent-send)",
        "(deny lsopen)",
        '(deny process-exec (subpath (param "EGO_APP")))',
        '(deny network-outbound (remote unix-socket (subpath (param "TMUX"))))',
        f'(deny network-outbound (remote unix-socket (regex #"{_LAUNCHD_SOCKETS}")))',
        ";; 5. other programs' control sockets (herdr, screen, zellij, wezterm, emacs, nvim, Jupyter; the container engines",
        ";;    unless the human allowed them): not readable, not writable, not connectable (G-A56)",
        *([] if not ctl else ["(deny file-read* file-write*", *[f'  (subpath (param "CTL_{i}"))' for i in range(len(ctl))], ")",
                              "(deny network-outbound (remote unix-socket", *[f'  (subpath (param "CTL_{i}"))' for i in range(len(ctl))],
                              "))"]),
        f'(deny network-outbound (remote unix-socket (regex #"{_MAC_TMP_SOCKETS}")))',
    ]
    return "\n".join(lines) + "\n", params


def sandbox_argv(st, workdir: str, home: str | None = None, allow_docker: bool = False, environ=None, slot=None) -> list[str]:
    """The sandbox-exec prefix (macOS). The display / session variables are unset with /usr/bin/env, like bwrap's --unsetenv."""
    prof, params = sbpl_profile(st, workdir, home, allow_docker=allow_docker, environ=environ, slot=slot)
    a = [SANDBOX_EXEC, "-p", prof]
    for k, v in params.items():
        a += ["-D", f"{k}={v}"]
    a.append("/usr/bin/env")
    for k in hide_env(environ, allow_docker):
        a += ["-u", k]
    return a + [f"{FENCED_ENV}=1"]


def fence_argv(st, workdir: str, allow_docker: bool = False) -> list[str]:
    return (sandbox_argv(st, workdir, allow_docker=allow_docker) if sys.platform == "darwin"
            else bwrap_argv(st, workdir, allow_docker=allow_docker))


def kind() -> str:
    return "sandbox-exec" if sys.platform == "darwin" else "bubblewrap"


_probe_cache: dict[str, str | None] = {}


def apparmor_userns_policy() -> bool | None:
    """Public kernel policy only; None when unavailable, never changes it."""
    if sys.platform != "linux":
        return None
    try:
        with open("/proc/sys/kernel/apparmor_restrict_unprivileged_userns") as f:
            value = f.read(16).strip()
            return value == "1" if value in ("0", "1") else None
    except OSError:
        return None


def apparmor_userns_restricted() -> bool:
    return apparmor_userns_policy() is True


def apparmor_hint() -> str:
    """Per-binary Ubuntu 24.04+ fix; administrators review existing profiles first."""
    return ("Ubuntu 24.04+：保持 kernel.apparmor_restrict_unprivileged_userns=1。由管理员检查已有 bwrap profile；"
            "若缺失，在 /etc/apparmor.d/bwrap-agentj 放下列配置（仅 /usr/bin/bwrap 获 userns，不覆盖已有 profile）：\n"
            "abi <abi/4.0>,\ninclude <tunables/global>\n"
            "profile bwrap-agentj /usr/bin/bwrap flags=(unconfined) {\n  userns,\n}\n"
            "sudo apparmor_parser -r /etc/apparmor.d/bwrap-agentj；然后 agentj doctor --offline。"
            " / Keep the system restriction enabled; an administrator can permit userns only for /usr/bin/bwrap "
            "with this profile and reload it. Review existing profiles first; rerun doctor after repair.")


def problem(st, workdir: str) -> str | None:
    """None when the fence starts on this machine, else a short reason (cached per process). macOS: the probe also checks
    that the profile really applies (the state directory must be unreadable from inside)."""
    if sys.platform == "darwin":
        if not os.access(SANDBOX_EXEC, os.X_OK):
            return "no_sandbox_exec"
    elif sys.platform != "linux":
        return "unsupported_os"
    elif not bwrap_exe():
        return "no_bwrap"
    key = f"{st.root}|{workdir}"
    if key in _probe_cache:            # cached answers never wait for another thread's probe (event-loop callers)
        return _probe_cache[key]
    with _PROBE_LOCK:
        return _problem(st, workdir, key)


def _problem(st, workdir: str, key: str) -> str | None:
    if key not in _probe_cache:
        try:
            st.perm_dir.mkdir(mode=0o700, exist_ok=True)
            if sys.platform == "darwin":
                probe = ["/bin/sh", "-c", 'ls "$1" >/dev/null 2>&1 && exit 3; exit 0', "probe", _real(str(st.root))]
                r = subprocess.run(sandbox_argv(st, workdir) + probe, capture_output=True, timeout=10, cwd=workdir)
                _probe_cache[key] = None if r.returncode == 0 else "sandbox_failed"
            else:
                dev, ok, done, turned_on = PRIVATE_DEV[0], False, False, False
                try:
                    ok, err = _bwrap_starts(st, workdir)
                    if not ok and not SHARED_PROC[0] and PROC_MOUNT_ERROR.search(err) and shared_proc_allowed():
                        SHARED_PROC[0] = turned_on = True
                        ok, _ = _bwrap_starts(st, workdir)
                        if not ok:
                            st.log("fence_shared_proc", result="refused", why="start")
                    if ok and SHARED_PROC[0]:
                        ok = shared_proc_check(st, workdir)
                        if ok:
                            st.log("fence_shared_proc", result="on")
                    done = True
                finally:
                    if turned_on and not (done and ok):    # never left on without a passed check; one verified stays
                        SHARED_PROC[0] = False
                        PRIVATE_DEV[0] = dev
                _probe_cache[key] = None if ok else ("apparmor_userns" if apparmor_userns_restricted() else "bwrap_failed")
        except (OSError, subprocess.TimeoutExpired):
            _probe_cache[key] = "sandbox_failed" if sys.platform == "darwin" else "bwrap_failed"
    return _probe_cache[key]


def _bwrap_starts(st, workdir: str) -> tuple[bool, bytes]:
    r = subprocess.run(bwrap_argv(st, workdir) + ["/bin/sh", "-c", "exit 0"], capture_output=True, timeout=10, env=launch_environment())
    err = r.stderr or b""
    if r.returncode != 0 and PRIVATE_DEV[0]:
        PRIVATE_DEV[0] = False
        r = subprocess.run(bwrap_argv(st, workdir) + ["/bin/sh", "-c", "exit 0"], capture_output=True, timeout=10,
                           env=launch_environment())
        err += r.stderr or b""
        if r.returncode != 0:
            PRIVATE_DEV[0] = True
        else:
            st.log("fence_private_dev", result="unavailable")
    return r.returncode == 0, err


def mode() -> str:
    return "shared-proc" if SHARED_PROC[0] else "full"


def wrap(st, argv: list[str], workdir: str, allow_docker: bool = False, slot=None, empty_tmp=False) -> list[str]:
    if sys.platform == "darwin":
        return sandbox_argv(st, workdir, allow_docker=allow_docker, slot=slot) + argv
    a = bwrap_argv(st, workdir, allow_docker=allow_docker, slot=slot, empty_tmp=empty_tmp)
    exe = _real(shutil.which(argv[0]) or argv[0])
    if os.path.isfile(exe) and any(_under(exe, d) for d in ("/tmp", "/var/tmp")):
        a[(i := a.index("--")):i] = ["--ro-bind", exe, exe]   # an agent binary under /tmp (tests): only that file comes back, read-only
    return a + argv



# 0319 S1 (plan A): isolation off -> the Agent's whole tree still sees Agent J itself read-only ("light fence").
def _uv_home(venv: str, h: str) -> str | None:
    try:
        with open(os.path.join(venv, "pyvenv.cfg"), encoding="utf-8", errors="replace") as f:
            m = re.search(r"(?m)^home\s*=\s*(\S.*)$", f.read(8192))
    except OSError:
        return None
    pre = os.path.dirname(m[1].strip()) if m else ""
    p = _real(pre)   # chairman 12-15 (B): this interpreter only, not uv's whole python folder (uv python install)
    return p if pre and _under(p, h) and p not in (h, _real(h + "/.local"), _real(h + "/.local/share")) else None


def _interp(p: str) -> str:
    """Chairman 12-15 (B): of uv's interpreter folder only the one this install runs on stays read-only (uv python install)."""
    up = _real(os.path.dirname(sys.base_prefix))
    return _real(sys.base_prefix) if os.path.basename(p) == "python" and up == p else p


def _self_sets(st, home: str | None = None, environ=None) -> tuple[set, set]:
    """0319 S1: (code, rest) — Agent J's program files (the owner can unlock them: agentj unlock-self) and its interpreter,
    state, preferences, units and env (always read-only)."""
    from . import service
    from .preferences import path as preferences_path
    env = os.environ if environ is None else environ
    h = _real(home or env.get("HOME") or "~")
    data = env.get("XDG_DATA_HOME") or os.path.join(h, ".local/share")
    pys = {_interp(p) for p in code_ro(h)}
    venvs = {p for p in pys if os.path.isfile(os.path.join(p, "pyvenv.cfg"))}
    pys -= venvs
    for d in {env.get("UV_TOOL_DIR") or os.path.join(data, "uv/tools"), os.path.join(h, ".local/share/uv/tools")}:
        v = os.path.join(d, "agentj")
        if os.path.isdir(v) and not os.path.islink(v):
            venvs.add(_real(v))
            pys |= {u} if (u := _uv_home(v, h)) else set()
    out = pys | {_real(str(st.root)), _real(str(preferences_path().parent)), *other_states(st, home)}
    from .uv_list import self_paths
    out |= set(self_paths(h, config=env.get("XDG_CONFIG_HOME")))   # the classifier's set stays a subset of the RO set
    code = set(venvs)
    for b in {os.path.join(h, ".local/bin"), env.get("XDG_BIN_HOME") or "", env.get("UV_TOOL_BIN_DIR") or ""} - {""}:
        try:
            names = os.listdir(b)
        except OSError:
            continue
        for p in (os.path.join(b, n) for n in names):
            # security 0319-finish M1: a link counts only when it points into the venv (a relinked launcher must not open
            # the state root); a plain launcher file named agentj is itself
            if any(_under(_real(p), v) for v in venvs) or (os.path.basename(p) == "agentj" and not os.path.islink(p)
                                                           and os.path.isfile(p)):
                code.add(p)
    out -= code
    try:
        n = service.name()
        r = service.rescue_name(n)
    except Exception:  # noqa: BLE001 - a bad AGENTJ_SERVICE_NAME: the defaults
        n, r = ("net.agentj.host", "net.agentj.rescue") if sys.platform == "darwin" else ("agentj", "agentj-rescue")
    if sys.platform == "darwin":
        la = os.path.join(h, "Library/LaunchAgents")
        return code, out | {os.path.join(la, x) for x in (f"{n}.plist", f"{n}.env", f"{r}.plist")}
    cfg = env.get("XDG_CONFIG_HOME") or os.path.join(h, ".config")
    roots = [os.path.join(cfg, "systemd/user"), os.path.join(cfg, "systemd/user.control"), os.path.join(data, "systemd/user")]
    pre = n.split("-")[0] + "-.service.d"   # systemd prefix drop-in (applies to agentj-rescue too)
    if os.path.isfile(os.path.join(roots[0], f"{n}.service")):   # review H1: create what does not exist yet, then bind it read-only
        for d in roots:
            for x in ("service.d", pre, f"{n}.service.d", f"{r}.service.d"):
                with contextlib.suppress(OSError):
                    os.makedirs(os.path.join(d, x), 0o755, exist_ok=True)
        for f in (service.env_file(n, dict(env)), os.path.join(roots[0], f"{r}.env")):
            with contextlib.suppress(OSError):
                os.close(os.open(f, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600))
        with contextlib.suppress(OSError):
            os.makedirs(os.path.join(cfg, "environment.d"), 0o755, exist_ok=True)
        out.add(os.path.join(cfg, "environment.d"))
    out |= {os.path.join(d, f"{u}{x}") for d in roots for u in (n, r) for x in (".service", ".service.d", ".env")}
    out |= {os.path.join(d, x) for d in roots for x in ("service.d", pre)}
    return code, out - code


def self_ro_paths(st, home: str | None = None, environ=None) -> list[str]:
    """Agent J's units and state, read-only for the Agent; its own program files stay writable."""
    code, rest = _self_sets(st, home, environ)
    opened = _clear(code, rest)
    return sorted(p for p in code | rest if _real(p) not in opened and (sys.platform == "darwin" or os.path.lexists(p)))


def _clear(code, rest) -> set:
    """M1: what an unlock may open never equals, contains or lies inside a path that stays read-only (state, units …)."""
    fixed = {_real(p) for p in rest}
    return {c for c in {_real(p) for p in code} if not any(_under(c, r) or _under(r, c) for r in fixed)}


def self_code_paths(st, home: str | None = None, environ=None) -> list[str]:
    """Agent J's own program files, bound writable inside the light fence (real paths, as mounted)."""
    code, rest = _self_sets(st, home, environ)
    return sorted(p for p in _clear(code, rest) if os.path.lexists(p))


# Chairman 12-15 (B): setuid tools cannot gain privileges under bwrap (no_new_privs). Each listed one, when installed setuid
# / setgid, runs through the owner's systemd user manager instead: outside the light fence, as the owner's own shell runs it.
_SETUID_SHIMS = ("crontab", "at", "atq", "atrm", "batch")


def _setuid_tool(name: str) -> str | None:
    """L4: a root-owned setuid / setgid program in a system directory (never the caller's PATH), real path."""
    p = shutil.which(name, path=sys_path())
    try:
        if not p or not (s := os.stat(p)).st_mode & (stat.S_ISUID | stat.S_ISGID) or s.st_uid != 0:
            return None
    except OSError:
        return None
    p = _real(p)
    return p if any(_under(p, _real(d)) for d in sys_path().split(os.pathsep) if d) else None


def _shims(st, env) -> list[str]:
    import shlex
    run = shutil.which("systemd-run", path=sys_path())
    rt = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    if not run or not os.path.exists(os.path.join(rt, "systemd/private")):
        return []
    d, out = os.path.join(_real(str(st.root)), "fence-shims"), []
    for name in _SETUID_SHIMS:
        p = _setuid_tool(name)
        if not p:
            continue
        try:
            body = (f"#!/bin/sh\n# Agent J light fence: {name} is setuid, so it runs through your systemd user manager.\n"
                    'if [ -t 0 ] && [ -t 1 ]; then m=--pty; else m=--pipe; fi\n'
                    f'exec {shlex.quote(run)} --user --quiet --collect --wait "$m" --same-dir ${{EDITOR+-E EDITOR}} '
                    f'${{VISUAL+-E VISUAL}} ${{LANG+-E LANG}} ${{TERM+-E TERM}} -- {shlex.quote(p)} "$@"\n')
            f = os.path.join(d, name)
            os.makedirs(d, 0o700, exist_ok=True)
            try:
                with open(f, encoding="utf-8") as r:
                    same = r.read() == body
            except OSError:
                same = False
            if not same:
                with open(f + ".tmp", "w", encoding="utf-8") as w:
                    w.write(body)
                os.chmod(f + ".tmp", 0o755)
                os.replace(f + ".tmp", f)
        except OSError:
            continue
        out += ["--ro-bind", f, p]
    return out


def ro_argv(st, workdir: str, home: str | None = None, allow_docker: bool = False, environ=None) -> list[str]:
    """Light fence prefix (ARCHITECTURE ADR-0319-s1-readonly). Chairman 12-15 (B): protection against accidental edits only —
    user systemd, D-Bus, docker, the environment and setuid tools stay as the owner's shell has them (`allow_docker` kept
    for the callers' signature)."""
    env = os.environ if environ is None else environ
    home = _real(home or env.get("HOME") or "~")
    with contextlib.suppress(FileExistsError, FileNotFoundError):
        os.mkdir(st.perm_dir, 0o700)
    code, rest = _self_sets(st, home, env)
    opened = _clear(code, rest)   # 0.33.0: Agent J's own program files stay writable for the Agent
    ro = sorted(p for p in code | rest if sys.platform == "darwin" or os.path.lexists(p))
    perm, real = _real(str(st.perm_dir)), [_real(p) for p in ro]
    hand = os.path.join(_real(str(st.root)), "handoff")   # the shared-session handoff files the Agent writes (agentj-handoff)
    with contextlib.suppress(FileExistsError, FileNotFoundError):
        os.mkdir(hand, 0o700)
    if sys.platform == "darwin":   # a running sandbox cannot change: an unlock opens the next launches
        ro = [p for p in ro if _real(p) not in opened]
        real = [_real(p) for p in ro]
        pins = ancestors(real)
        prof = "\n".join(["(version 1)", "(allow default)", "(deny file-write*",
                          *[f'  (subpath (param "RO_{i}"))' for i in range(len(real))], *[f'  (literal (param "RO_L{i}"))' for i in range(len(ro))],
                          *[f'  (literal (param "PIN_{i}"))' for i in range(len(pins))], ")", '(allow file-write* (subpath (param "PERM")))', '(allow file-write* (subpath (param "HAND")))']) + "\n"
        params = {"PERM": perm, "HAND": hand, **{f"RO_{i}": p for i, p in enumerate(real)},
                  **{f"RO_L{i}": p for i, p in enumerate(ro)}, **{f"PIN_{i}": p for i, p in enumerate(pins)}}
        return [SANDBOX_EXEC, "-p", prof, *[x for k, v in params.items() for x in ("-D", f"{k}={v}")]]
    a = [exe("bwrap"), "--dev-bind", "/", "/", "--die-with-parent"]
    a += [x for d in ancestors(real) if not any(_under(d, r) for r in real) for x in ("--bind", d, d)]
    ro = sorted(dict.fromkeys(_real(p) if os.path.islink(p) else p for p in ro))   # a folder before what lies inside it
    # program files stay their own mount even while unlocked, so an unlock / its expiry flips running fences (set_code_writable)
    a += [x for p in ro for x in ("--bind" if _real(p) in opened else "--ro-bind", p, p)] + ["--bind", perm, perm]
    a += ["--bind", hand, hand] if os.path.isdir(hand) and not os.path.islink(hand) else []
    a += _shims(st, env)
    return a + ["--chdir", _real(workdir), "--"]


_FLIP = r"""
import ctypes, os, sys
fd, rw, paths = int(sys.argv[1]), sys.argv[2] == "rw", sys.argv[3:]
os.setns(fd, os.CLONE_NEWUSER | os.CLONE_NEWNS)
libc = ctypes.CDLL(None, use_errno=True)
class A(ctypes.Structure):
    _fields_ = [("set", ctypes.c_uint64), ("clr", ctypes.c_uint64), ("prop", ctypes.c_uint64), ("userns", ctypes.c_uint64)]
bad = 0
for p in paths:
    a = A(0, 1, 0, 0) if rw else A(1, 0, 0, 0)
    if libc.syscall(442, -100, p.encode(), 0x100, ctypes.byref(a), ctypes.sizeof(a)) != 0:   # mount_setattr, MOUNT_ATTR_RDONLY
        bad += 1
        print(p, os.strerror(ctypes.get_errno()), file=sys.stderr)
sys.exit(1 if bad == len(paths) else 0)
"""


def _points(pid: str) -> set:
    with open(f"/proc/{pid}/mountinfo", encoding="utf-8", errors="replace") as f:
        return {re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), ln.split()[4]) for ln in f if len(ln.split()) > 4}


def _modes(pid: str) -> dict:
    """mount point → 'ro' | 'rw' (the topmost mount wins)."""
    out = {}
    with open(f"/proc/{pid}/mountinfo", encoding="utf-8", errors="replace") as f:
        for ln in f:
            x = ln.split()
            if len(x) > 5:
                out[re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), x[4])] = "ro" if "ro" in x[5].split(",") else "rw"
    return out


def set_code_writable(st, writable: bool, home: str | None = None, failed: list | None = None) -> int:
    """Owner unlock / its expiry (Linux): flip Agent J's program-file mounts in every running light fence of this state
    directory, from outside (the owner of a user namespace holds every capability in it). → fences flipped; a fence whose
    mounts do not read back as asked is appended to `failed`. Security 0319-finish M2: only light fences of THIS instance —
    same PID namespace (the full fence has its own) and this instance's perm dir bound on its own (another instance's
    fence binds this state root whole)."""
    if not sys.platform.startswith("linux"):
        return 0
    code, root, uid = self_code_paths(st, home), _real(str(st.root)), os.getuid()
    perm, want = _real(str(st.perm_dir)), "rw" if writable else "ro"
    try:
        me, mine = os.readlink("/proc/self/ns/mnt"), os.readlink("/proc/self/ns/pid")
        pids = [p for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        return 0
    seen, n = set(), 0
    for pid in pids:
        try:
            if (os.stat(f"/proc/{pid}").st_uid != uid or (ns := os.readlink(f"/proc/{pid}/ns/mnt")) == me or ns in seen
                    or os.readlink(f"/proc/{pid}/ns/pid") != mine):
                continue
            points = _points(pid)
        except OSError:
            continue
        hit = [p for p in code if p in points]
        if root not in points or perm not in points or not hit:
            continue
        fd = None
        try:
            fd = os.pidfd_open(int(pid))                     # L6: pin the process, then re-check it is the same fence
            if os.readlink(f"/proc/{pid}/ns/mnt") != ns:
                continue
            seen.add(ns)
            subprocess.run([sys.executable, "-I", "-S", "-c", _FLIP, str(fd), want, *hit], pass_fds=(fd,),   # L5: no site
                           capture_output=True, timeout=10, env={"PATH": sys_path(), "LANG": "C"})
            modes = _modes(pid)                              # L1: read back every mount, not the helper's exit code
            if all(modes.get(p) == want for p in hit):
                n += 1
            elif failed is not None:
                failed.append(int(pid))
        except (OSError, subprocess.SubprocessError, ValueError):
            if failed is not None and ns in seen:
                failed.append(int(pid))
        finally:
            if fd is not None:
                os.close(fd)
    return n


_RO_CACHE: dict[str, str | None] = {}


def ro_problem(st, workdir: str) -> str | None:
    """None when the light fence starts, else the reason (probed once, logged)."""
    if getattr(st, "root", None) is None:
        return "no_state"
    key = f"{st.root}|{workdir}"
    if key in _RO_CACHE:
        return _RO_CACHE[key]
    with _PROBE_LOCK:
        if key not in _RO_CACHE:
            mac = sys.platform == "darwin"
            why = ("unsupported_os" if not mac and not sys.platform.startswith("linux") else
                   "no_sandbox_exec" if mac and not os.access(SANDBOX_EXEC, os.X_OK) else "no_bwrap" if not mac and not bwrap_exe() else None)
            if why is None:
                try:
                    r = subprocess.run(ro_argv(st, workdir) + ["/bin/sh", "-c", "exit 0"], capture_output=True, timeout=10,
                                       cwd=workdir, env={"PATH": sys_path(), "LANG": "C"})
                    why = None if r.returncode == 0 else "sandbox_failed" if mac else \
                        "apparmor_userns" if apparmor_userns_restricted() else "bwrap_failed"
                except (OSError, ValueError, TypeError, subprocess.SubprocessError):
                    why = "sandbox_failed" if mac else "bwrap_failed"
            _RO_CACHE[key] = why
            st.log("agent_ro_fence", status="unavailable" if why else "on", reason=why)
    return _RO_CACHE[key]


def ro_wrap(st, argv: list[str], workdir: str, allow_docker: bool = False) -> list[str]:
    """argv inside the light fence; unchanged when it cannot start."""
    if ro_problem(st, workdir):
        return list(argv)
    try:
        return ro_argv(st, workdir, allow_docker=allow_docker) + list(argv)
    except (OSError, ValueError, TypeError):
        st.log("agent_ro_fence", status="unavailable", reason="argv_failed")
        return list(argv)

REASONS = {
    "unsupported_os": "这个系统上还没有 Agent 隔离（支持 Linux 与 macOS；Windows 请用 WSL2）",
    "no_bwrap": "没找到 bubblewrap（bwrap），Agent 隔离起不来：在Agent J 主机上装上它（Ubuntu / Debian / WSL：sudo apt-get install -y bubblewrap socat；其它：dnf / pacman install bubblewrap）",
    "apparmor_userns": "bubblewrap 起不来且 AppArmor userns 限制开启；请用 agentj doctor 查看仅 /usr/bin/bwrap 的修法",
    "bwrap_failed": "bubblewrap 起不来（多半是系统禁止了非特权用户命名空间，或在容器里），Agent 隔离起不来",
    "no_sandbox_exec": "这台 Mac 上没有 /usr/bin/sandbox-exec，Agent 隔离起不来",
    "sandbox_failed": "macOS 沙箱（sandbox-exec）起不来（Agent J 自己是不是已经在别的沙箱里运行？），Agent 隔离起不来",
}
REASONS_EN = {
    "no_bwrap": "bubblewrap (bwrap) is missing; on the Agent J host run: sudo apt-get install -y bubblewrap socat (Ubuntu / Debian / WSL)",
    "bwrap_failed": "bubblewrap failed; check user namespaces and container policy",
    "apparmor_userns": "AppArmor blocks user namespaces; ask for agentj doctor repair guidance",
    "no_sandbox_exec": "macOS sandbox-exec is missing",
    "sandbox_failed": "macOS sandbox-exec failed; check whether Agent J is already sandboxed",
    "unsupported_os": "isolation is supported on Linux and macOS; use WSL2 on Windows",
}


def once_card_text(lang, reason) -> str:
    """The 「本次不隔离运行」 card's host-written head (P138 / P219; 0313-open ruling 9 restores it on the list path):
    why the sandbox is unavailable, how to repair it, and what approving this one launch means."""
    if str(lang or "").lower().startswith("en"):
        return ("Sandbox unavailable; Agent J has not started: " + REASONS_EN.get(reason, "isolation check failed")
                + ".\nRepair the isolation tool and retry; installation/admin approval can be completed on the phone.\n"
                "Run this launch without isolation: it may access local files and credentials. The owner confirms on a "
                "paired remote; this launch only.")
    return ("沙箱不可用，Agent J 尚未启动：" + REASONS.get(reason, "隔离检查失败") + "。\n修复隔离工具后重试；"
            "需要安装或管理员权限时，可在手机上批准。\n本次不隔离运行：批准后会在沙箱外运行，可能访问本机文件和凭据。"
            "仅本次启动有效，需主人在已配对的遥控器上确认。")


def no_dump() -> None:
    """Make this process non-dumpable: same-user processes cannot ptrace it or read /proc/<pid>/{mem,environ,fd} (Linux);
    on macOS refuse debugger attachment (PT_DENY_ATTACH)."""
    try:
        import ctypes
        if sys.platform == "linux":
            ctypes.CDLL(None, use_errno=True).prctl(4, 0, 0, 0, 0)   # PR_SET_DUMPABLE = 4
        elif sys.platform == "darwin":
            ctypes.CDLL(None, use_errno=True).ptrace(31, 0, None, 0)   # PT_DENY_ATTACH = 31
    except (OSError, AttributeError):
        pass
