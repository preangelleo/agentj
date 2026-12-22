"""Resolve harness executables without ever executing a mise/asdf shim.

Only known version-manager wrappers are bypassed. Explicit executable overrides
remain authoritative, except one naming an older version in the same version-manager tree (`pin_stale`). Claude manager installs default to the highest executable version;
explicit manager selections remain authoritative. No subprocess is used during resolution.
"""
from pathlib import Path
import json
import os
import re
import shutil
import stat
import tomllib
from . import fence

owner_path = getattr(fence, "owner_path", lambda e: e.get("PATH", ""))
NAMES = ("claude", "codex", "opencode", "kimi", "qwen", "dsh")
ENV = {n: "AGENTJ_" + n.upper() + "_BIN" for n in (*NAMES, "gemini")}
SETUP = ".local/share/agentj-setup/npm"


def wrapper(path):
    try:
        p = Path(path)
        with p.open("rb") as f:
            data = f.read(8192)
        if data.startswith(b"#!") and re.search(rb"\b(?:mise|asdf)(?:[ /\\]|$)", data):
            return True
        return any(x in p.parts for x in ("shims",)) and any(x in p.parts for x in ("mise", "asdf"))
    except OSError:
        return False


def installations(name, environ=None):
    e = os.environ if environ is None else environ
    home = Path(e.get("HOME", str(Path.home())))
    paths = [Path(d) / name for d in owner_path(e).split(os.pathsep) if d]
    paths += [home / ".opencode/bin" / name] if name == "opencode" else []
    for manager in (Path(e.get("MISE_DATA_DIR", str(home / ".local/share/mise"))),
                    Path(e.get("ASDF_DATA_DIR", str(home / ".asdf")))):
        folder = manager / "installs" / name
        if folder.is_dir():
            for ver in sorted(folder.iterdir()):
                paths += [ver / name, ver / "bin" / name]
    explicit = e.get(ENV[name]) or e.get(ENV[name].replace("AGENTJ_", "AGENTJARVIS_"))
    if explicit:
        paths.insert(0, Path(str(home / explicit[2:]) if explicit.startswith("~/") else explicit))
    out = []
    for p in paths:
        if p.is_file() and os.access(p, os.X_OK):
            s = str(p.absolute())
            if s not in out:
                out.append(s)
    return out


def _selected(name, e):
    home = Path(e.get("HOME", str(Path.home())))
    try:
        cfg = Path(e.get("MISE_CONFIG_FILE", str(Path(e.get("XDG_CONFIG_HOME", str(home / ".config"))) / "mise/config.toml")))
        value = tomllib.loads(cfg.read_text()).get("tools", {}).get(name)
        if isinstance(value, str):
            return value
        if isinstance(value, dict) and isinstance(value.get("version"), str):
            return value["version"]
    except (OSError, ValueError):
        pass
    try:
        for line in (home / ".tool-versions").read_text().splitlines():
            fields = line.split()
            if len(fields) == 2 and fields[0] == name:
                return fields[1]
    except OSError:
        pass
    return None


def version_sibling(a, b):
    """P282: the same install tree, another version — the paths differ in exactly one component and both differing
    components carry a digit (…/releases/0.156.0-aarch64-apple-darwin/bin/codex vs …/releases/0.162.1-…/bin/codex;
    …/claude/versions/2.1.283 vs …/2.1.290; …/mise/installs/codex/0.156.0/… vs …/0.162.1/…)."""
    pa, pb = Path(a).parts, Path(b).parts
    if len(pa) != len(pb):
        return False
    diff = [(x, y) for x, y in zip(pa, pb) if x != y]
    if len(diff) != 1:
        return False
    def component(value):
        # Installer versions may have an unchanged platform prefix/suffix. Never heal a new pin down to an old PATH.
        m = re.fullmatch(r"([^0-9]*)([0-9]+(?:\.[0-9]+)+)([^0-9].*)?",value)
        return (m[1],m[3],tuple(int(n) for n in m[2].split("."))) if m else None
    old, new = map(component,diff[0])
    return bool(old and new and old[:2] == new[:2] and new[2] > old[2])


def resolve(name, environ=None):
    """P282: a saved path (AGENTJ_<NAME>_BIN, e.g. the one `agentj service install` wrote) that a self-updating harness
    has left behind is not used: missing → reason "pin_missing", another version of the same install tree than the one
    PATH finds now → "pin_stale" (Mac seat 10-14: the service kept codex 0.156.0's release folder after codex updated
    itself to 0.162.1). Both fall back to what PATH resolves; `pinned` keeps the saved path for the report."""
    e = os.environ if environ is None else environ
    if e.get(ENV[name]) or e.get(ENV[name].replace("AGENTJ_", "AGENTJARVIS_")):
        r = _resolve(name, e)
        if r["reason"] in ("explicit", "missing"):
            fresh = _resolve(name, {k: v for k, v in e.items() if k not in (ENV[name], ENV[name].replace("AGENTJ_", "AGENTJARVIS_"))})
            pin = r["path"] or (str(Path(r["requested"]).absolute()) if r["requested"] else None)
            if fresh["reason"] != "ambiguous_install" and fresh["path"] and pin and pin != fresh["path"]:
                sibling = version_sibling(pin, fresh["path"])
                if not sibling and name == "opencode" and r["path"]:
                    # The 1.x installer/manager and 2.x native/npm installer have
                    # different trees. Only supersede an old versioned pin after
                    # verifying both executable versions; arbitrary owner pins win.
                    old_major = re.search(r"(?:^|/)installs/opencode/(\d+)\.", pin)
                    if old_major and int(old_major[1]) == 1:
                        from .harness import version_of
                        old, current = version_of(r["path"]), version_of(fresh["path"])
                        sibling = bool(old and current and re.search(r"(?:^|\s)v?1\.", old)
                                       and re.search(r"(?:^|\s)v?2\.", current))
                if sibling:
                    return {**fresh, "reason": "pin_missing" if r["path"] is None else "pin_stale", "pinned": r["requested"], "via": fresh["reason"]}
        return r
    return _resolve(name, e)


def _real(p):
    """Review 1205 r2-2: a link the owner (so an Agent) can write must not pass for the root-owned program it points at —
    it keeps its own name, and fence.unfenced runs it fenced."""
    r = str(Path(p).resolve())
    t = getattr(fence, "trusted", None)
    return r if not t or t(p) or not t(r) else os.path.abspath(p)


def _resolve(name, e):
    override = e.get(ENV[name]) or e.get(ENV[name].replace("AGENTJ_", "AGENTJARVIS_"))
    home = Path(e.get("HOME", str(Path.home())))
    original = (str(home / override[2:]) if override.startswith("~/") else override) if override else shutil.which(name, path=owner_path(e))
    # V1: last, the npm prefix of R14's official install (setup_native.worker)
    for native in [] if original or override else [home / ".opencode/bin/opencode"] * (name == "opencode") + [home / SETUP / "bin" / name]:
        if native.is_file() and os.access(native, os.X_OK):
            original = str(native)
            break
    result = {"requested": original, "path": None, "wrapper": False, "reason": "missing"}
    if not original or not Path(original).is_file() or not os.access(original, os.X_OK):
        return result
    if not wrapper(original):
        result.update(path=_real(original), reason="explicit" if override else "path")
        return result
    result["wrapper"] = True
    options = [p for p in installations(name, e)
               if not wrapper(p) and any(x in Path(p).parts for x in ("mise", ".asdf"))]
    selected = _selected(name, e)
    matches = [p for p in options if selected and selected in Path(p).parts]
    chosen = matches if matches else options if not selected else []
    chosen = list(dict.fromkeys(_real(p) for p in chosen))
    if len(chosen) == 1:
        result.update(path=chosen[0], reason="wrapper_bypassed")
    else:
        result["reason"] = "wrapper_ambiguous" if options else "wrapper_no_install"
        if name == "claude" and options:
            result.update(reason="ambiguous_install", hint="Set AGENTJ_CLAUDE_BIN to an executable, or select a version with mise / asdf / 用 AGENTJ_CLAUDE_BIN 或 mise / asdf 选定版本")
            # Numeric install-folder versions, never lexical (2.1.308 > 2.1.97).
            # Do not override a manager selection that names a missing version.
            ranked = []
            for path in chosen if not selected else []:
                parts = Path(path).parts
                version = next((parts[i + 2] for i in range(len(parts) - 2)
                                if parts[i:i + 2] == ("installs", name)), "")
                m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", version)
                if m:
                    ranked.append((tuple(map(int, m.groups())), path))
            if ranked:
                result["path"] = max(ranked)[1]
    return result


def trees(environ=None):
    """#455 F3 B: [(name, real dir)] of harness install trees in known layouts (ADR-#455 F3 B)."""
    e = os.environ if environ is None else environ
    home = Path(e.get("HOME", str(Path.home())))
    cands = [(n, m / "installs" / n) for n in ("claude", "codex", "opencode")
             for m in (Path(e.get("MISE_DATA_DIR", str(home / ".local/share/mise"))), Path(e.get("ASDF_DATA_DIR", str(home / ".asdf"))))]
    cands += [("opencode", home / ".opencode/bin"), ("claude", home / ".local/share/claude/versions")]
    out, h = [], os.path.realpath(home).rstrip("/") + "/"
    for n, p in cands:
        r = os.path.realpath(p)
        if os.path.isdir(r) and not h.startswith(r.rstrip("/") + "/") and all(r != t for _, t in out):
            out.append((n, r))
    return out


SYS_DIRS = ("/usr/local/bin", "/usr/bin", "/bin", "/usr/local/sbin", "/usr/sbin", "/sbin")   # seam: tests use a fake root


def pin_dir(name, environ=None):
    """#455 pin: the folder of `name`'s install tree (`trees`) holding it — the tree, `latest`, else the highest version."""
    for t in (t for n, t in trees(environ) if n == name):
        try:
            vs = sorted((v for v in os.listdir(t) if re.fullmatch(r"v?\d+(\.\d+)*", v)),
                        key=lambda v: [int(x) for x in re.findall(r"\d+", v)])
        except OSError:
            continue
        for d in (os.path.join(t, v, b).rstrip("/") for v in ("", "latest", *vs[::-1]) for b in ("", "bin")):
            f = os.path.join(d, name)
            if os.path.isfile(f) and os.access(f, os.X_OK):
                return d
    return None


def pinned(name, environ=None):
    """#455 `busy run` pin (ADR-#455 F3 B pin): PATH = that folder, the sealed system dirs, then the old entries (only the
    order changes); BASH_ENV ENV SHELLOPTS BASHOPTS BASH_FUNC_* LD_* PYTHON* dropped."""
    from .peer_origin import _sealed
    e = dict(os.environ if environ is None else environ)
    head = [d for d in (pin_dir(name, e),) if d] + [d for d in SYS_DIRS if _sealed(d, want="dir")]
    e["PATH"] = os.pathsep.join(dict.fromkeys(head + (e["PATH"].split(os.pathsep) if e.get("PATH") else [])))
    return {k: v for k, v in e.items() if k not in ("BASH_ENV", "ENV", "SHELLOPTS", "BASHOPTS")
            and not k.startswith(("LD_", "PYTHON", "BASH_FUNC_"))}


def claude_version(path):
    """(2, 1, 354) of an installed Claude Code from its own folder — package.json (npm) or the version folder — never run."""
    real = Path(os.path.realpath(path))
    for d in list(real.parents)[:4]:
        try:
            fd = os.open(d / "package.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)      # an Agent may have put a FIFO there
            try:
                data = os.read(fd, 65536) if stat.S_ISREG(os.fstat(fd).st_mode) else b""
            finally:
                os.close(fd)
            got = json.loads(data)
            text = got["version"] if got.get("name") == "@anthropic-ai/claude-code" else ""
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            continue
        if m := re.match(r"(\d+)\.(\d+)\.(\d+)", str(text)):
            return tuple(map(int, m.groups()))
    for before, part in zip(real.parts, real.parts[1:]):
        if before in ("claude", "claude-code", "versions") and (m := re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", part)):
            return tuple(map(int, m.groups()))
    return None


def claude_for(version, path, environ=None):
    """The Claude Code to continue a conversation of `version` ("2.1.330") with: `path`, unless that one is known to be older
    (Homebrew's 2.1.97 next to an npm one under nvm) and a newer is installed. The owner's explicit pin always wins. With
    isolation on a root-owned `path` is only replaced by another root-owned one: the rest a fenced Agent could have planted."""
    e = os.environ if environ is None else environ
    want = re.match(r"(\d+)\.(\d+)\.(\d+)", str(version))
    have = path and claude_version(path)
    if not want or not have or have >= (want := tuple(map(int, want.groups()))) or any(
            e.get(k) for k in (ENV["claude"], ENV["claude"].replace("AGENTJ_", "AGENTJARVIS_"))):
        return path
    strict = fence.trusted(path) and not fence.isolation_off()
    home = Path(e.get("HOME", str(Path.home())))
    dirs = [d for d in owner_path(e).split(os.pathsep) if os.path.isabs(d)] + [str(home / ".local/bin")]
    dirs += sorted(map(str, (home / ".nvm/versions/node").glob("*/bin")))
    seen = {os.path.join(d, "claude") for d in dirs}
    found = [(v, _real(p)) for p in seen if os.path.isfile(p) and os.access(p, os.X_OK) and not (strict and not fence.trusted(p)) and not wrapper(p) and (v := claude_version(p)) and v >= want]
    return max(found)[1] if found else path
