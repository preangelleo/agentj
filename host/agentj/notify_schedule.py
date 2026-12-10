"""Project visible scheduled command arguments to literal notify sources, never execute them."""
import json
import os
import re
import shlex

from . import notify, privacy, static_shell

_VALUE_OPTIONS = frozenset(("--title", "--text", "--file", "--from"))


def _argv_name(argv):
    if len(argv) < 4 or os.path.basename(argv[0]) != "agentj" or argv[1] != "notify":
        return None
    name = None
    args = iter(argv[2:])
    for arg in args:
        if arg == "--json":
            continue
        flag, sep, value = arg.partition("=")
        if flag not in _VALUE_OPTIONS:
            return None  # unsupported flag or registration command, rather than a post
        if not sep:
            value = next(args, None)
            if value is None or (value.startswith("--") and not any(c.isspace() for c in value)):
                return None
        if flag == "--from":
            name = value
    try:
        return notify.check_name(name)
    except notify.Refused:
        return None


def _shell_argv(command):
    if len(command) > 8192:
        return
    for words, _ in static_shell._statements(command) or ():
        raw = [token for _, _, token, redirect in words if not redirect]
        while raw and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", raw[0]):
            raw.pop(0)
        try:
            yield [shlex.split(token)[0] for token in raw]
        except (ValueError, IndexError):
            continue


def names(command):
    if isinstance(command, str):
        # Cron supplies the unescaped percent suffix as stdin, never as code.
        cmds = _shell_argv(re.split(r"(?<!\\)%", command, maxsplit=1)[0])
    elif isinstance(command, list) and command and all(isinstance(x, str) for x in command):
        cmds = (command,)
    else:
        return
    for argv in cmds:
        name = _argv_name(argv)
        if name and privacy.redact(name, paths=True) == name:
            yield name


def run(argv):
    """Keep CLI-owned schedule inspection on SECURITY-1205's system executables."""
    if not argv or argv[0] not in ("systemctl", "busctl", "crontab", "launchctl"):
        return None
    from . import fence, systasks
    try:
        return systasks._run([fence.exe(argv[0]), *argv[1:]])
    except OSError:
        return None


def _payload(run, argv, wire_type):
    try:
        result = json.loads(run(argv) or "")
    except (TypeError, ValueError):
        return []
    if not isinstance(result, dict) or result.get("type") != wire_type:
        return []
    data = result.get("data")
    return data if isinstance(data, list) else []


def systemd_argv(run, unit, system):
    """Read effective service argv from systemd, using its typed D-Bus interface."""
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.@:-]{0,254}\.service", unit):
        return
    bus = ["busctl", *([] if system else ["--user"]), "--json=short"]
    dest = "org.freedesktop.systemd1"
    paths = _payload(run, [*bus, "call", dest, "/org/freedesktop/systemd1", dest + ".Manager", "GetUnit", "s", unit], "o")
    if len(paths) != 1 or not isinstance(paths[0], str) or not re.fullmatch(
            r"/org/freedesktop/systemd1/unit/[A-Za-z0-9_]+", paths[0]):
        return
    start = _payload(run, [*bus, "get-property", dest, paths[0], dest + ".Service", "ExecStart"], "a(sasbttttuii)")
    for entry in start[:16]:
        if (isinstance(entry, list) and len(entry) == 10 and isinstance(entry[0], str)
                and isinstance(entry[1], list) and entry[1]):
            # The executable and argv[0] can differ when the unit uses @.
            yield [entry[0], *entry[1][1:]]
