"""ADR-0308-fingerprint-scope C (chairman 2026-11-11): native deletion in the main thread goes to the Agent J trashbin.

The main session (owner and heartbeat turns, its sub-agents; launched or attached/shared) and the host-dispatched
background jobs Agent J launches (orders, `agentj busy run` native jobs) delete through `agentj delete <paths…>` (moved
into the trashbin, 24 h). A pre-tool hook that sees a local native deletion DENIES it with that hint — never a card,
never a rewrite of arbitrary shell. User-created, tested automations (scheduled tasks and their workflow steps) keep real
deletion: the host marks those launches `_delete_mode = "real"` in the adapter cfg it builds itself (tasks._exec only;
orders are never marked — 0.30.8 security r1 M1). The key is never read from config.json (state.agent_config builds a
closed dict), a tool field or model text; anything without the host's mark is "trash" (the stricter reading).

0313-open (security r2 B-1/B-2): a speed bump, not a boundary. native_delete names one of SHAPES in a local call
(danger.unwrap wrappers, `sh -c`, `toybox`, `chroot`, literal stdin of a local shell), reading program names as written,
via static_shell.resolve and via a literal fallback (`VAR=word`, `${VAR:-word}`, `$(echo|which word)`, aliases). A
reading whose expansion passes danger.MAX_CMD is abandoned. Remote calls, data words and unresolvable names are never
guessed. Exact coverage and known residuals: ARCHITECTURE ADR-0308-fingerprint-scope, 0313-open amendment.
"""
from __future__ import annotations

import os
import re

PROGRAMS = frozenset({'rm', 'rmdir', 'unlink'})
# the other native permanent-delete shapes (danger._simple delete.* labels); what native_delete() returns, besides PROGRAMS
SHAPES = PROGRAMS | frozenset({'find -delete', 'trash --empty', 'gio trash --empty', 'gio remove', 'trash-empty',
                               'trash-rm', 'shred', 'srm', 'wipe'})
REAL, TRASH = 'real', 'trash'
REASON = 'native_delete_use_trash'
_SHELL_OPS = ('bash', 'exec_command', 'shell_command', 'execute_command', 'shell')
_DIRECT = frozenset({'trash-empty', 'trash-rm', 'shred', 'srm', 'wipe'})
_EMPTY = frozenset({'-e', '--empty', '--force-empty', '--rm'})
_EXEC = frozenset({'-exec', '-execdir', '-ok', '-okdir'})
_FD_EXEC = frozenset({'-x', '--exec', '-X', '--exec-batch'})
_NAME = r'([A-Za-z0-9_./+-]+)'
_DEFAULT = re.compile(r'\$\{[A-Za-z_]\w*:?[-=]' + _NAME + r'\}')
_LOOKUP = re.compile(r'\$\(\s*(?:which|command\s+-v|type\s+-[pP])\s+' + _NAME + r'\s*\)|'
                     r'`\s*(?:which|command\s+-v|type\s+-[pP])\s+' + _NAME + r'\s*`')
_ECHO_WORDS = re.compile(r'\$\(\s*echo\s+((?:[A-Za-z0-9_./=:+,@%-]+[ \t]*)+)\)|`\s*echo\s+((?:[A-Za-z0-9_./=:+,@%-]+[ \t]*)+)`')
_USE = r'\$(?:\{(?P<b>[A-Za-z_]\w*)\}|(?P<n>[A-Za-z_]\w*))(?![\w])'
_ANY_USE = re.compile(r'(?P<w>)' + _USE)
_HEAD_USE = re.compile(r'(?:^|(?<=[;&|(\n{])|(?<=\bthen)|(?<=\bdo)|(?<=\belse))(?P<w>[ \t]*)' + _USE, re.M)
_MULTICALL = frozenset({'toybox'})
_SHELL_VARS = frozenset({'$SHELL', '${SHELL}', '$BASH', '${BASH}'})


class _TooLong(Exception):
    """A reading grew past danger.MAX_CMD (B-1)."""

HINT = ('Agent J：不要用原生 {prog} 删除。请改用 `agentj delete <路径…>`：文件移进 Agent J 回收站（保留 24 小时，可恢复），'
        '不弹卡。这次没有执行。 / Agent J: do not delete with native {prog}. Use `agentj delete <paths…>` instead: it moves '
        'the files into the Agent J trashbin (kept 24 h, restorable), no card. Not run.')


def mode(cfg) -> str:
    """'real' only when host code marked this launch a user automation; everything else 'trash'."""
    return REAL if isinstance(cfg, dict) and cfg.get('_delete_mode') == REAL else TRASH


def native_delete(tool, tool_input) -> str | None:
    """The shape (one of SHAPES: 'rm' | 'rmdir' | 'unlink' | 'find -delete' | …) of a local native deletion in this
    shell call, or None."""
    from . import policy_registry
    if not isinstance(tool, str) or not isinstance(tool_input, dict):
        return None
    operation = policy_registry.harness_tool(tool).rsplit('__', 1)[-1].rsplit('.', 1)[-1].lower()
    if operation not in _SHELL_OPS:
        return None
    text = tool_input.get('command', tool_input.get('cmd', ''))
    if isinstance(text, list):
        import shlex
        text = shlex.join(str(w) for w in text)
    if not isinstance(text, str) or not text.strip():
        return None
    try:
        return _scan(text, 0)
    except Exception:  # noqa: BLE001 — an unparseable command is not guessed at (the harness decides)
        return None


def _scan(text, depth):
    """Readings: as written, static_shell.resolve, literal fallback; one past danger.MAX_CMD is abandoned (B-1)."""
    from . import danger
    if depth > 2 or len(text) > danger.MAX_CMD:
        return None
    readings = [text, _resolved(text)]
    for heads in (False, True):
        try:
            readings.append(_literal(text, heads))
            break
        except _TooLong:
            continue
    for src in dict.fromkeys(r for r in readings if r is not None):
        if (shape := _calls(src, depth)):
            return shape
    return None


def _resolved(text):
    """static_shell.resolve when its output stays within danger.MAX_CMD (a use costs ≤ 5× the assignment + 2)."""
    from . import danger, static_shell
    statements = static_shell._statements(static_shell._continuations(text))
    if statements is None:
        return None
    longest = {}
    for words, _ in statements:
        for word in words:
            if (m := re.match(r'([A-Za-z_]\w*)=', word[2])):
                longest[m[1]] = max(longest.get(m[1], 0), len(word[2]))
    bound = len(text)
    for m in static_shell._VAR.finditer(text):
        bound += 5 * longest.get(m[1] or m[2], 0) + 2
        if bound > danger.MAX_CMD:
            return None
    return static_shell.resolve(text)


def _literal(text, heads):
    """Literal program-name spelling, repeated for chains; never executed. `heads`: command-position uses only."""
    from . import danger
    exp = text
    for _ in range(4):
        new = _DEFAULT.sub(lambda m: m.group(1), exp)
        new = danger._ECHO_SUBST.sub(lambda m: (danger.ansi_c if m.group(1) == 'printf' else str)(
            next(g for g in m.groups()[1:] if g is not None)), new)
        new = _ECHO_WORDS.sub(lambda m: (m.group(1) or m.group(2)).strip(), new)
        new = _LOOKUP.sub(lambda m: m.group(1) or m.group(2), new)
        values = {}
        for m in danger._ASSIGN_LIT.finditer(new):
            value = next((g for g in m.groups()[1:] if g is not None), '')
            if value:
                values.setdefault(m.group(1), value)      # first literal wins, as in danger._expand_assign
        if values:
            use = _HEAD_USE if heads else _ANY_USE
            grown = len(new)
            for m in use.finditer(new):
                grown += len(values.get(m['b'] or m['n'], ''))
                if grown > danger.MAX_CMD:
                    raise _TooLong
            new = use.sub(lambda m: m['w'] + values[m['b'] or m['n']] if (m['b'] or m['n']) in values else m[0], new)
        if new == exp:
            break
        exp = new
    return exp


def _calls(text, depth):
    from . import danger
    calls, aliases = [], {}
    commands = danger.lex(text)
    for i, command in enumerate(commands):
        words = list(command.words)
        while words and danger._ASSIGN.match(words[0]):
            words.pop(0)
        if words[:1] == ['command'] and any(w.startswith('-') and set(w[1:]) & {'v', 'V'} for w in words[1:2]):
            continue                                    # `command -v rm` runs nothing
        bodies = _bodies(words)
        inner = []
        for call in danger.unwrap(command):
            if 'remote' in call.flags:
                continue
            inner.append(call)
            if _shell(call) and 'shell_c' not in call.flags and not bodies:
                bodies += _stdin_bodies(command, call, commands[i - 1] if i else None)
            if call.name in _MULTICALL or call.name == 'chroot':
                inner += _multicall(call)
        for body in bodies:
            if (shape := _scan(body, depth + 1)):
                return shape
        for call in inner:
            calls.append(call)
            if call.name == 'alias':
                for arg in call.args:
                    name, eq, value = arg.partition('=')
                    if eq and name and not name.startswith('-') and (shape := _scan(value, depth + 1)):
                        aliases[name] = shape
    for call in calls:
        if (shape := _shape(call, depth) or (aliases.get(call.name) if call.name != 'alias' else None)):
            return shape
    return None


def _shell(call):
    from . import danger
    return call.name in danger._SHELLS or (call.raw[:1] and call.raw[0] in _SHELL_VARS)


def _stdin_bodies(command, call, before):
    """A local shell's literal stdin: heredoc body, here-string word, or a piped `echo` / `printf`."""
    from . import danger
    if command.docs:
        return [doc[2] for doc in command.docs]
    if command.heredoc:                                # here-string
        return [a for a in call.args if not a.startswith('-')]
    if command.piped and before is not None and before.owner is command.owner and not before.piped:
        words = list(before.words)
        if words[:1] == ['echo']:
            while len(words) > 1 and re.fullmatch(r'-[neE]+', words[1]):
                words.pop(1)
            return [' '.join(words[1:])]
        if words[:1] == ['printf'] and len(words) > 1:
            fmt = danger.ansi_c(words[1]).replace('%%', '%')
            return [fmt.replace('%s', ' '.join(words[2:])) if '%s' in fmt else fmt]
    return []


def _multicall(call):
    """`toybox rm x` / `chroot [opts] ROOT rm x` run the command after them."""
    from . import danger
    args = list(call.args)
    if call.name == 'chroot':
        while args and args[0].startswith('-'):
            args.pop(0)
        args = args[1:]
    return danger.unwrap(danger.Cmd(args)) if args else []


def _bodies(words):
    """BODY of a local `sh -c` / `$SHELL -c` / `script -c` / `eval`, behind wrappers only (not `ssh h bash -c`)."""
    from . import danger
    for i, word in enumerate(words):
        name = danger._base(word)
        if name == 'eval':
            return [' '.join(words[i + 1:])]
        if name in danger._SHELLS or word in _SHELL_VARS or name == 'script':
            k = i + 1
            while k < len(words) and words[k].startswith('-') and words[k] not in ('-', '--'):
                if name == 'script' and words[k].startswith('--command='):
                    return [words[k].split('=', 1)[1]]
                if not words[k].startswith('--') and 'c' in words[k][1:]:
                    return words[k + 1:k + 2]
                if words[k] == '--command':
                    return words[k + 1:k + 2]
                k += 1
            return []
        if not (word.startswith('-') or word.isdigit() or danger._ASSIGN.match(word) or name in danger._WRAP_ARG):
            return []
    return []


def _shape(call, depth):
    from . import danger
    name, args = os.path.basename(call.name or ''), list(call.args)
    low = [a.lower() for a in args]
    if name in PROGRAMS or name in _DIRECT:
        return name
    if name in ('find', 'gfind', 'bfs'):
        k = 0
        while k < len(args):
            if args[k] in _EXEC:                         # `-exec CMD ;` was unwrapped on its own; its words are not find's
                k += 1
                while k < len(args) and args[k] not in (';', '+', '\\;'):
                    k += 1
            elif args[k] == '-delete':
                return 'find -delete'
            k += 1
        return None
    if name in ('fd', 'fdfind'):
        k = next((i for i, a in enumerate(args) if a in _FD_EXEC), None)
        if k is not None and depth < 2:
            for inner in danger.unwrap(danger.Cmd(args[k + 1:])):
                if (shape := _shape(inner, depth + 1)):
                    return shape
        return None
    if name == 'gio':
        if low[:1] == ['remove']:
            return 'gio remove'
        return 'gio trash --empty' if low[:1] == ['trash'] and any(a in _EMPTY for a in low[1:]) else None
    if name in ('trash', 'trash-put', 'rmtrash') and any(a in _EMPTY for a in low):
        return 'trash --empty'
    return None


def hint(prog: str) -> str:
    return HINT.format(prog=prog if prog in SHAPES else 'rm')


def denial(cfg, tool, tool_input) -> str | None:
    """The deny text for a pre-tool hook, or None (not a native delete, or a user automation)."""
    if mode(cfg) == REAL:
        return None
    prog = native_delete(tool, tool_input)
    return hint(prog) if prog else None
