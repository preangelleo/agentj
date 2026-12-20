"""Host turn classification and the closed-read helpers used by ADR-0307 off-list policy."""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import json
import os
import re
from pathlib import Path

KINDS = ("heartbeat", "background_done", "compact_resume", "approval_review")
# Listing branches only: jcards_todo.command / jcards_cal.command / jcards list / uv list / inbox avatar-log (read-only).
DUE = (("card", "todo", "due"), ("card", "cal", "due"))
DUE_COMMANDS = tuple("agentj " + " ".join(shape) for shape in DUE)
DUE_ONLY = frozenset(c + flag for c in DUE_COMMANDS for flag in ("", " --json"))
AGENTJ_READ = (("card", "list"), ("card", "todo", "list"), ("card", "cal", "list"),
               *DUE, ("uv", "list"), ("inbox", "avatar-log"))
REPORT_READERS = ("cat", "head", "tail")
READERS = frozenset((*REPORT_READERS, "nl", "wc"))
READ_TOOL, LIST_DIR = "Read", "ls"
FILTERS = {"grep": "grep", "sed": "sed -n"}
SYSTEM_READS = (READ_TOOL, *REPORT_READERS, LIST_DIR, *FILTERS.values(), *DUE_COMMANDS)
READ_HINT = ", ".join(SYSTEM_READS)
_VALUE_FLAGS = {"head": {"-n", "-c"}, "tail": {"-n", "-c"}}
_FLAGS = {"cat": {"-n", "-b", "-A", "-v", "-E", "-T", "-s"}, "nl": {"-ba"}, "wc": {"-l", "-w", "-c", "-m"},
          "head": set(), "tail": set()}
_HARNESS_SKILLS = (".claude/skills", ".agents/skills", ".codex/skills", ".config/opencode/skills")
_NATIVE_COMPLETION = contextvars.ContextVar("native_completion", default=None)


def _main_send(host):
    from . import approval_review, provenance
    agent = getattr(host, "agent", None)
    if (agent is None or provenance._paired_source() is not provenance._UNSET or provenance._REQUEST.get() is not provenance._UNSET
            or provenance.task_scope() is not None or approval_review.ORIGIN.get() is not None
            or provenance._shared_child(agent) is not provenance._UNSET):
        return None
    return getattr(agent, "cur_send", None)


def is_native_completion(host):
    native = _NATIVE_COMPLETION.get()
    return native is not None and native[0] is host and native[1] is asyncio.current_task()


def is_completion(host):
    """A main-thread completion, including a source-unknown status-only retry."""
    if is_native_completion(host):
        return True
    from .background_done import CompletionSend
    return type(_main_send(host)) is CompletionSend


def is_host_completion(host):
    return _NATIVE_COMPLETION.get() is None and kind(host) == 'background_done'


@contextlib.contextmanager
def native_completion_request(host):
    token = _NATIVE_COMPLETION.set((host, asyncio.current_task()))
    try:
        yield
    finally:
        _NATIVE_COMPLETION.reset(token)


def kind(host):
    """The host-known kind of the main turn running now, or None. Any task / paired / peer / child scope → None."""
    from . import approval_review, compose, provenance
    from .background_done import CompletionSend
    from .heartbeat import HeartbeatSend
    send = _main_send(host)
    if send is None or provenance.normalize(getattr(send, "source", None))["kind"] != "system" or getattr(send, "hook_notice", None):
        return None
    if type(send) is HeartbeatSend:
        return "heartbeat"
    if type(send) is CompletionSend:
        return "background_done"
    if type(send) is not compose.Send:
        return None
    if send.by == "compact_resume" and getattr(send, "compact_resume", None) is True:
        return "compact_resume"
    meta = getattr(send, "approval_review", None)
    if send.by == "approval-review" and isinstance(meta, dict):
        item = approval_review._outbox(host).get(meta.get("event_id"))
        if item is not None and item.get("target") == approval_review.thread_ref(host.agent) and item.get("request_id") == meta.get("id"):
            return "approval_review"
    return None


def _within(path, root):
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def _skill_roots():
    pkg = os.path.realpath(Path(__file__).with_name("skills"))
    try:
        names = json.loads(Path(__file__).with_name("bundled_skills.json").read_text())["skills"]
    except (OSError, ValueError, KeyError, TypeError):
        names = []
    home = os.path.expanduser("~")
    roots = []
    for name in names:
        if not isinstance(name, str) or not name.startswith("agentj-") or "/" in name:
            continue
        roots.append(os.path.join(pkg, name))
        for rel in _HARNESS_SKILLS:
            base = os.path.realpath(os.path.join(home, rel))
            here = os.path.join(base, name)
            # A harness copy counts only where the skill folder itself is that folder (no symlink escape elsewhere).
            if os.path.realpath(here) == here or _within(os.path.realpath(here), pkg):
                roots.append(os.path.realpath(here))
    return roots


def _path(word, cwd):
    if not isinstance(word, str) or not word or any(c in word for c in "*?[]{}`\n\x00"):
        return None
    for prefix in ("$HOME/", "${HOME}/"):
        if word.startswith(prefix):
            word = "~/" + word[len(prefix):]
    if "$" in word:
        return None
    word = os.path.expanduser(word)
    return os.path.realpath(word if os.path.isabs(word) else os.path.join(cwd or os.sep, word))


def _target(real):
    """A regular `.md` file in a bundled agentj skill folder; nothing else (no logs in 0.30.6, security r2 N1)."""
    if real and os.path.isfile(real) and real.endswith(".md") and any(_within(real, r) for r in _skill_roots()):
        return "skill_doc"
    return None


def filter_operands(simple):
    """Return filenames only. A grep pattern cannot introduce options, sed may only print line ranges."""
    args = list(simple.args)
    if simple.name == "grep":
        while args and re.fullmatch(r"-[EFivnchHwxoq]+", args[0]):
            args.pop(0)
        if args[:1] == ["--"]:
            args.pop(0)
        elif args and args[0].startswith("-"):
            return None
        if not args or not args.pop(0):
            return None
    elif (simple.name == "sed" and len(args) >= 2 and args[0] == "-n"
          and re.fullmatch(r"[0-9]+(?:,[0-9]+)?p", args[1])):
        args = args[2:]
    else:
        return None
    return None if any(not w or w.startswith("-") for w in args) else args


def filter_line(text, commands):
    """danger.lex flattens control operators. Retain only |, && and ; outside literal quotes."""
    if len(text) > 8192 or any(c in text for c in "$`<>\\\n\r\x00"):
        return False
    line = re.sub(r"""(?:'[^']*'|"[^"]*")""", "Q", text)
    if re.search(r"""['"(){}*?#\[\]~!]""", line):
        return False
    parts = re.split(r"([|&;]+)", line)
    return (len(parts) == len(commands) * 2 - 1 and all(w.strip() for w in parts[::2])
            and all(op in ("|", "&&", ";") and (op == "|") == cmd.piped
                    for op, cmd in zip(parts[1::2], commands[1:])))


def _operands(simple):
    """File operands of one reader, or None when an option is outside its closed list (tail -f, wc --files0-from …)."""
    values, flags, out, args = _VALUE_FLAGS.get(simple.name, set()), _FLAGS[simple.name], [], list(simple.args)
    i = 0
    while i < len(args):
        a = args[i]
        if a in values and i + 1 < len(args) and args[i + 1].lstrip("+-").isdigit():
            i += 2
            continue
        if simple.name in ("head", "tail") and len(a) > 1 and a[0] == "-" and a[1:].isdigit():
            i += 1
            continue
        if a.startswith("-"):
            if a not in flags:
                return None
            i += 1
            continue
        out.append(a)
        i += 1
    return out


def classify(host, tool, inp, cwd, turn):
    """'agentj_read' | 'skill_doc' | 'mixed' when this exact request is one of the narrow read shapes, else None."""
    from . import danger
    from .approval_material import _external
    if not isinstance(inp, dict) or _external(tool, inp):
        return None
    if tool in ("Read", "read"):
        if set(inp) - {"file_path", "filePath", "path", "offset", "limit"}:
            return None
        return _target(_path(inp.get("file_path") or inp.get("filePath") or inp.get("path"), cwd))
    if tool not in ("Bash", "bash", "shell", "exec_command") or not isinstance(inp.get("command"), str):
        return None
    commands = danger.lex(inp["command"])
    if not commands:
        return None
    found, here = set(), cwd
    for command in commands:
        if (command.subst or command.heredoc or command.ins or command.piped or command.redirs
                or getattr(command, "owner", None) is not None):
            return None
        simples = danger.unwrap(command)
        if len(simples) != 1:
            return None
        s = simples[0]
        if s.ins or s.redirs or s.flags or command.words[:1] != [s.name]:
            return None
        if s.name == "cd" and len(s.args) == 1:
            here = _path(s.args[0], here)
            if here is None or not os.path.isdir(here):
                return None
            continue
        if s.name == "agentj":
            if not any(tuple(s.args[:len(p)]) == p for p in AGENTJ_READ):
                return None
            found.add("agentj_read")
            continue
        if s.name not in READERS:
            return None
        operands = _operands(s)
        if not operands:
            return None
        for word in operands:
            target = _target(_path(word, here))
            if target is None:
                return None
            found.add(target)
    if not found:
        return None
    return found.pop() if len(found) == 1 else "mixed"
