"""Merge native directory defaults. The paired settings action can only withdraw."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from sys import platform
import tempfile

from . import mac_folders, __version__, codex_perm, harness_setup, instance


def _downloads(home):
    if platform == "linux":
        path = Path(os.getenv("XDG_CONFIG_HOME") or home / ".config") / "user-dirs.dirs"
        try:
            for line in path.read_text().splitlines():
                match = re.fullmatch(r'\s*XDG_DOWNLOAD_DIR="([^"]*)"\s*(?:#.*)?', line)
                if match:
                    return Path(match[1].replace("$HOME/", str(home) + "/", 1))
        except FileNotFoundError:
            pass
    return home / "Downloads"


def _temp():
    if platform == "darwin":
        return Path(subprocess.check_output(["/usr/bin/getconf", "DARWIN_USER_TEMP_DIR"],
                                            text=True, timeout=3).strip())
    return Path(os.getenv("TMPDIR") or "/tmp")


def _roots(work):
    home = Path.home().resolve()
    paths = []
    complete = True
    for source in (lambda: Path(work).expanduser(), lambda: _downloads(home), _temp):
        try:
            path = source()
            with mac_folders.access(path):
                real = path.resolve()
                if not path.is_absolute() or path.is_symlink() or ".." in path.parts:
                    raise ValueError
            # macOS /tmp and /var are aliases under /private.
            if path != real and platform == "darwin" and path.parts[1:2] in (("tmp",), ("var",)):
                if real != Path("/private", *path.parts[1:]):
                    raise ValueError
            elif path != real:
                raise ValueError
            if real == home or (real in home.parents and path != Path("/tmp")):
                raise ValueError
            if real == Path("/private/var/folders"):
                raise ValueError
            if not real.is_relative_to(home) and not any(real.is_relative_to(p) for p in
                    ("/tmp", "/var/tmp", "/private/tmp", "/private/var/folders")):
                if len(real.parts) < 3 or real.parts[1] in (
                        "bin", "boot", "dev", "etc", "lib", "lib64", "proc", "root", "run", "sbin",
                        "sys", "usr", "var", "private", "System", "Library", "Applications", "home", "Users"):
                    raise ValueError
            if real.is_relative_to(home) and real.relative_to(home).parts[0] in (
                    ".ssh", ".gnupg", ".config", ".claude", ".codex", ".local", "Library"):
                raise ValueError
            with mac_folders.access(path):
                if path.exists() and not path.is_dir():
                    raise ValueError
            if str(path) not in paths:
                paths.append(str(path))
        except (ValueError, OSError, RuntimeError, subprocess.SubprocessError):
            complete = False
    return paths, complete


def _digest(text):
    return hashlib.sha256(text.encode()).hexdigest() if text is not None else None


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _merge(name, path, wanted, state, save, storage):
    """Journal ownership before replace, including recovery after a crash between files."""
    import tomlkit
    if not path.is_absolute() or path.parent.is_symlink():
        raise ValueError
    old, _ = codex_perm._read(path)  # regular files only, no symlinks or blocking FIFOs
    identity = _digest(str(path.parent.resolve() / path.name))
    prev = state.get(name, {})
    if prev and prev["path"] != identity:
        raise ValueError
    if "pending" in prev:
        if prev["pending"] == _digest(old):
            prev = prev["next"]
        elif prev["before"] == _digest(old):
            prev = prev["prior"]
        else:
            raise ValueError
        state[name] = prev
        save()
    if not wanted and not prev.get("owned"):
        return True

    claude = name == "claude"
    section, key = ("permissions", "additionalDirectories") if claude else ("sandbox_workspace_write", "writable_roots")
    doc = (json.loads(old if old is not None else "{}", object_pairs_hook=_unique)
           if claude else tomlkit.parse(old or ""))
    if not isinstance(doc, dict):
        raise ValueError
    table = doc.get(section, {})
    if not isinstance(table, dict):
        raise ValueError
    current = table.get(key, [])
    if not isinstance(current, list) or not all(isinstance(v, str) for v in current):
        raise ValueError

    owned = [v for v in prev.get("owned", []) if v in current]
    values = list(current)
    for item in owned:
        if item not in wanted:
            values.remove(item)
    # Respect an owner's manual removal on the next upgrade too.
    additions = [v for v in wanted if v not in values and v not in prev.get("targets", [])]
    values.extend(additions)
    after = dict(path=identity, targets=wanted, owned=[v for v in owned if v in wanted] + additions,
                 new_table=prev.get("new_table", section not in doc), new_key=prev.get("new_key", key not in table))
    if values != list(current):
        if section not in doc:
            doc[section] = {}
        table = doc[section]
        if not values and after["new_key"]:
            del table[key]
            if not table and after["new_table"]:
                del doc[section]
        elif key in table:
            # Edit TOML arrays in place to keep their surrounding comments.
            items = table[key]
            for item in owned:
                if item not in wanted:
                    items.remove(item)
            items.extend(additions)
        else:
            table[key] = values
        text = json.dumps(doc, ensure_ascii=False, indent=2) + "\n" if claude else tomlkit.dumps(doc)
        if old is not None:
            fd, _ = tempfile.mkstemp(dir=storage, prefix=path.name+".agentj-", suffix=".bak")
            with os.fdopen(fd, "wb") as backup:
                backup.write(old.encode())
                backup.flush()
                os.fsync(backup.fileno())
        state[name] = dict(path=identity, prior=prev, before=_digest(old), pending=_digest(text), next=after)
        save()
        harness_setup._replace(path, old.encode() if old is not None else None, text.encode())
    if state.get(name) != after:
        state[name] = after
        save()
    return all(item in values for item in wanted)


def _apply(st, work, withdraw):
    # Native settings are shared by all seats of this OS account. Only the primary
    # host owns these defaults. A secondary seat cannot widen or restore them.
    if not harness_setup.enabled() or instance.current() != 1 or platform not in ("linux", "darwin"):
        return None
    from . import preferences
    if preferences.under_test() and Path.home().resolve() == Path(preferences.real_home()).resolve():
        return None
    with st.file_lock("directory-defaults"):
        # The existing protected upgrade tree covers both originals and ownership.
        storage = st.root / "upgrade-cache" / "directory-defaults"
        for directory in (storage.parent, storage):
            directory.mkdir(mode=0o700, exist_ok=True)
            if directory.is_symlink() or directory.stat().st_uid != os.getuid():
                raise ValueError
        journal = storage / "ownership.json"
        raw, _ = codex_perm._read(journal)
        state = json.loads(raw, object_pairs_hook=_unique) if raw is not None else {"off": False}
        if type(state["off"]) is not bool:
            raise ValueError

        def save():
            st.write_private(journal, json.dumps(state).encode())

        if withdraw and not state["off"]:
            state.update(off=True, complete=False)
            save()
        if not state["off"] and not work:
            return None
        # The installer and the service may have different TMPDIR values.
        # Do not reinterpret an ordinary service restart as an upgrade.
        stamp = [__version__, str(Path(work).expanduser())] if not state["off"] else None
        if state.get("installed") == stamp and state.get("complete"):
            return "off" if state["off"] else "on"
        wanted, complete = ([], True) if state["off"] else _roots(work)
        for name, path in (("claude", harness_setup.claude_settings()), ("codex", harness_setup.codex_config())):
            if state["off"] and name not in state:
                continue
            try:
                if not _merge(name, path, wanted, state, save, storage):
                    complete = False
            except Exception:  # do not send config text, paths or parser messages to diagnostics
                complete = False
        if state.get("installed") != stamp or state.get("complete") != complete:
            state.update(installed=stamp, complete=complete)
            save()
        return ("off" if state["off"] else "on") if complete else "partial"


def prepare(st, work):
    try:
        return _apply(st, work, False)
    except Exception:
        return "partial"


def revoke(st):
    try:
        return _apply(st, None, True)
    except Exception:
        return "partial"
