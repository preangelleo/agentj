"""Local deletion audit for PreToolUse. Only the harness and independent policy checks decide.
The launch mode is retained for existing launchers. No native delete is redirected.

native_delete names one of SHAPES in a local call
(danger.unwrap wrappers, `sh -c`, `toybox`, `chroot`, literal stdin of a local shell), reading program names as written,
via static_shell.resolve and via a literal fallback (`VAR=word`, `${VAR:-word}`, `$(echo|which word)`, aliases). A
reading whose expansion passes danger.MAX_CMD is abandoned. Remote calls, data words and unresolvable names are never
guessed. Exact coverage and known residuals: ARCHITECTURE ADR-0308-fingerprint-scope, 0313-open amendment.
"""
from __future__ import annotations

import hashlib
import os
import re

PROGRAMS = frozenset({'rm', 'rmdir', 'unlink'})
# the other native permanent-delete shapes (danger._simple delete.* labels); what native_delete() returns, besides PROGRAMS
SHAPES = PROGRAMS | frozenset({'find -delete', 'trash --empty', 'gio trash --empty', 'gio remove', 'trash-empty',
                               'trash-rm', 'shred', 'srm', 'wipe'})
REAL, TRASH = 'real', 'trash'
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


def mode(cfg) -> str:
    """'real' only when host code marked this launch a user automation; everything else 'trash'."""
    return REAL if isinstance(cfg, dict) and cfg.get('_delete_mode') == REAL else TRASH


def native_delete(tool, tool_input) -> str | None:
    """The shape (one of SHAPES: 'rm' | 'rmdir' | 'unlink' | 'find -delete' | …) of a local native deletion in this
    shell call, or None."""
    hits = _deletions(tool, tool_input)
    return hits[0][0] if hits else None


def _deletions(tool, tool_input):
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
    # A compound command can contain both literal and statically resolved deletes.
    # Keep one reading so a wrapper and its expanded equivalent do not double count.
    return max((_calls(src, depth) for src in dict.fromkeys(readings) if src), key=len, default=[])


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
    calls, aliases, hits = [], {}, []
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
            hits.extend(_scan(body, depth + 1) or [])
        for call in inner:
            calls.append(call)
            if call.name == 'alias':
                for arg in call.args:
                    name, eq, value = arg.partition('=')
                    if eq and name and not name.startswith('-') and (shape := _scan(value, depth + 1)):
                        aliases[name] = shape[0][0]
    for call in calls:
        if (shape := _shape(call, depth) or (aliases.get(call.name) if call.name != 'alias' else None)):
            hits.append((shape, call.args))
    return hits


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


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _targets(program, args):
    # Hash the operand spelling, never expand a glob, resolve a symlink or store a command.
    options = True
    for arg in args[1:] if program == 'gio remove' else args:
        if options and arg == '--':
            options = False
        elif program == 'find -delete' and arg.startswith('-'):
            break
        elif not options or not arg.startswith('-') or arg == '-':
            yield _digest(arg)


def audit(tool, inp, *, host=None, event=None, cwd=None, phase='PreToolUse'):
    """Observe the request, not its outcome. Audit failures cannot decide a native permission."""
    try:
        hits = _deletions(tool, inp)
        if not hits:
            return
        from .state import State
        st = host.st if host is not None else State()
        ev = event or {}
        turn = getattr(host, 'cur_turn', None)
        detail = {'turn': turn if type(turn) is int else None}
        for key in ('session_id', 'turn_id', 'tool_use_id'):
            if isinstance(ev.get(key), str):
                detail[key + '_sha256'] = _digest(ev[key])
        directory = inp.get('workdir') or ev.get('cwd') or cwd
        if isinstance(directory, str):
            detail['cwd_sha256'] = _digest(directory)
        # The wrapper parser may also see the inner shell body. One bounded event per tool use.
        programs = list(dict.fromkeys(program for program, _ in hits))
        files = list(dict.fromkeys(target for program, args in hits for target in _targets(program, args)))
        if len(files) > 16:
            detail['targets_sha256'] = _digest(''.join(files))
        st.log('native_delete', phase=phase, program=programs[0], types=programs,
               files=files[:16], count=len(files), detail=detail)
    except Exception:  # A missing state directory or malformed input must not create a denial.
        return
