"""Explicit Agent J command UV list. No shell/effect heuristics or source grants.

Each command executor calls Host.ask with its semantic command name. Native tools
(including Bash strings mentioning these commands) follow the harness; the actual
Agent J executor owns the fresh UV check.
"""
from types import MappingProxyType

# 0.31.19 shadow mode: new/tightened PreToolUse rules default to 'shadow' (log would_block to host.log, never block)
# until 24h real-command replay proves 0 false positives. Rules with false positives stay 'shadow' in this release.
RULE_MODES = {
    'r0319_landing_direct': 'enforce',       # 24h replay: 0 false positives
    'r0319_landing_read': 'shadow',          # 24h replay: 156 false positives -> stays shadow in 0.31.19
    'r0319_protected_targets': 'enforce',    # 24h replay: 0 false positives on 0.31.19 self_paths/writers
    'r0319_script_hits': 'shadow',           # 24h replay: 106 false positives -> stays shadow in 0.31.19
    'r0319_taint_agentj_marked': 'enforce',  # 24h replay: 0 false positives (with --help excluded)
}


def rule_mode(rule: str) -> str:
    return RULE_MODES.get(rule, 'enforce')


def _log_would_block(host, rule: str, tool: str, reason: str, detail: str = '') -> None:
    st = getattr(host, 'st', None)
    log = getattr(st, 'log', None)
    if callable(log):
        log('would_block', rule=rule, tool=str(tool or ''), reason=reason, detail=str(detail or '')[:120])
def credential_paths(host=None, *, env=None):
    """Explicit metadata inventory only; never discovers or reads secret values."""
    import os
    from . import keys_found, provider_runtime, shared_tts
    env = host_environment(host) if env is None else env
    home = env.get('HOME') or os.path.expanduser('~')
    paths = [os.path.join(home, 'coding', '.env'), provider_runtime.env_path(), str(shared_tts.credential_file())]
    paths += keys_found.extra_files(getattr(host, 'preferences', None))
    root = getattr(getattr(host, 'st', None), 'root', None)
    if root is not None:
        from .hooks import owner_secret_paths
        paths += owner_secret_paths(root, home)
        if rule_mode('r0319_landing_direct') == 'enforce':
            paths += landing_paths(host)
    return [p for p in (_credential_path(p, home, home) for p in paths) if p]


def landing_paths(host):
    """0319 R2-C: every file a secret card saved into."""
    import os
    from pathlib import PurePath
    from .elevate import read_results
    st = getattr(host, 'st', None)
    rows = read_results(st).values() if isinstance(getattr(st, 'root', None), PurePath) else ()
    return sorted({w['path'] for w in (r.get('where') for r in rows) if isinstance(w, dict) and isinstance(w.get('path'), str)
                   and os.path.isabs(w['path'])})


_RECURSE = {'grep': 'rR', 'egrep': 'rR', 'fgrep': 'rR', 'cp': 'rRa', 'scp': 'r', 'zip': 'r'}
_ALWAYS = frozenset({'rg', 'rsync', '7z', '7za', 'zstd'})
_RUNNERS = ('python', 'node', 'nodejs', 'bash', 'sh', 'zsh', 'dash', 'ruby', 'perl', 'php', 'deno', 'bun', 'tsx', 'source', '.')


_LANDING_BOUND_L = r'(?:^|[\s\'"`=(\[{,;<>|&:])'
_LANDING_BOUND_R = r'(?:$|[\s\'"`)\]},;<>|&:?#\\])'
_LANDING_STOP = frozenset(' \t\r\n\'"`()[]{};,<>|&=:\\')


def _landing_mentions(text, landings, directories, home):
    """True iff `text` names a landing by full path or by a standalone path component resolving to one."""
    import os
    import re
    if not text or not landings:
        return False
    real_home = os.path.realpath(home) if home else ''
    full_forms = set()
    bases = set()
    for land in landings:
        full_forms.add(land)
        base = os.path.basename(land)
        if base:
            bases.add(base)
        for h in {home, real_home} - {''}:
            prefix = h.rstrip(os.sep) + os.sep
            if land.startswith(prefix):
                rel = land[len(prefix):]
                full_forms.update(('~/' + rel, '$HOME/' + rel, '${HOME}/' + rel))
    for cand in full_forms:
        if cand in text and re.search(_LANDING_BOUND_L + re.escape(cand) + _LANDING_BOUND_R, text):
            return True
    if not bases:
        return False
    pat = re.compile(
        r'(?:^|[\s\'"`=(\[{,;<>|&:/])('
        + '|'.join(re.escape(b) for b in sorted(bases, key=len, reverse=True))
        + r')(?=$|[\s\'"`)\]},;<>|&:?#\\])',
        re.M,
    )
    seen = set()
    for m in pat.finditer(text):
        start, end = m.start(1), m.end(1)
        if start > 0 and text[start - 1] == '/':
            i = start - 1
            while i > 0 and text[i - 1] not in _LANDING_STOP:
                i -= 1
            if i >= 7 and text[i - 7:i] == '${HOME}':
                i -= 7
            token = text[i:end]
        else:
            token = text[start:end]
        if token in seen:
            continue
        seen.add(token)
        for here in directories:
            resolved = _credential_path(token, here, home)
            if resolved and os.path.realpath(resolved) in landings:
                return True
    return False


def _landing_read(call, directories, landings, home):
    """R2-C: a recursive read of a folder holding a landing, or a program / script naming one."""
    import fnmatch
    import os
    args = [a for a in call.args if isinstance(a, str)]
    flags = ''.join(a[1:] for a in args if a.startswith('-') and not a.startswith('--'))
    longs = {a.split('=', 1)[0] for a in args if a.startswith('--')}
    deep = call.name in _ALWAYS or (call.name in _RECURSE and (set(flags) & set(_RECURSE[call.name]) or longs & {
        '--recursive', '--dereference-recursive', '--archive'})) or (call.name in ('tar', 'bsdtar') and (
        set(flags + (args[0] if args and not args[0].startswith('-') else '')) & set('cru') or longs & {'--create', '--append'}))
    if deep:
        skip = [a.split('=', 1)[1] for a in args if a.startswith('--exclude=')]
        hidden = call.name == 'rg' and not ({'--hidden', '--no-ignore', '-uu', '-uuu'} & set(args) or '.' in flags)
        ops = [a for a in args if not a.startswith('-')]
        if call.name in ('grep', 'egrep', 'fgrep', 'rg') and not ({'-e', '-f', '--regexp', '--file'} & longs | {
                a[:2] for a in args if a[:2] in ('-e', '-f')}):
            ops = ops[1:]                                       # the pattern
        ops = ops or ['.']
        ops = ops[:-1] if call.name in ('cp', 'scp', 'rsync') and len(ops) > 1 else ops     # the last one is where it goes
        for land in landings:
            base = os.path.basename(land)
            if any(fnmatch.fnmatch(base, x) for x in skip) or (hidden and base.startswith('.')):
                continue
            for here in directories:
                for op in ops:
                    top = _credential_path(op, here, home)
                    real = top and os.path.realpath(top)
                    if real and os.path.isdir(real) and (land + os.sep).startswith(real.rstrip(os.sep) + os.sep):
                        return True
    runner = call.name.startswith(_RUNNERS) or '/' in (call.raw[0] if call.raw else '')
    if not runner:
        return False
    words = args + ([call.raw[0]] if '/' in (call.raw[0] if call.raw else '') else [])
    for w in words:
        if _landing_mentions(w, landings, directories, home):
            return True
        for here in directories:
            p = _credential_path(w, here, home)
            if p and os.path.realpath(p) in landings:
                return True
            try:
                if p and os.path.isfile(p) and os.path.getsize(p) <= 1 << 20:
                    with open(p, 'rb') as f:
                        text = f.read().decode('utf-8', 'replace')
                    if _landing_mentions(text, landings, directories | {os.path.dirname(os.path.realpath(p))}, home):
                        return True
            except OSError:
                pass
    return False


def _credential_path(path, cwd, home):
    import os
    if not isinstance(path, str) or not path:
        return None
    for prefix in ('${HOME}/', '$HOME/', '~/'):
        if path.startswith(prefix):
            path = os.path.join(home, path[len(prefix):])
            break
    if any(c in path for c in '$`*?[') or path.startswith('~'):
        return None
    return os.path.abspath(path if os.path.isabs(path) else os.path.join(cwd or os.getcwd(), path))


def credential_reads(tool, inp, *, host=None, cwd=None, env=None):
    """Known raw-read operands only, not confinement of arbitrary runtime code."""
    import os
    from . import danger, policy_registry, static_shell
    env = host_environment(host) if env is None else env
    home = env.get('HOME') or os.path.expanduser('~')
    protected = credential_paths(host, env=env)
    landings = {os.path.realpath(p) for p in landing_paths(host)}
    canonical = {os.path.realpath(p) for p in protected}
    from .state_paths import account_home, trash_path
    from . import trash as _trash
    binned = {os.path.realpath(os.path.join(trash_path(h), _trash.ENTRIES)) for h in {account_home(), home} if h}
    identities = set()
    for path in protected:
        try:
            row = os.stat(path); identities.add((row.st_dev, row.st_ino))
        except OSError:
            pass
    def matches(path, directory):
        actual = _credential_path(path, directory, home)
        if actual is None:
            return False
        if actual in protected or os.path.realpath(actual) in canonical:
            return True
        real = os.path.realpath(actual)
        if any(real == b or real.startswith(b + os.sep) for b in binned):
            return True
        try:
            row = os.stat(actual)
            return (row.st_dev, row.st_ino) in identities
        except OSError:
            return False
    inp = inp if isinstance(inp, dict) else {}
    if not isinstance(tool, str):
        return False
    operation = policy_registry.harness_tool(tool).rsplit('__', 1)[-1].rsplit('.', 1)[-1].lower()
    if operation in ('read', 'read_file', 'file_read', 'view_image'):
        return any(matches(inp.get(key), cwd) for key in ('file_path', 'path', 'filename', 'absolute_path'))
    if operation not in ('bash', 'exec_command', 'shell_command', 'execute_command'):
        return False
    directory = _credential_path(inp.get('workdir'), cwd, home) if inp.get('workdir') else cwd
    text = inp.get('command', inp.get('cmd', ''))
    if not isinstance(text, str):
        return False
    import shlex
    text = static_shell.resolve('HOME=' + shlex.quote(home) + ';\n' + text)
    statements = static_shell._statements(text)
    # Unsupported control/program syntax retains native permissions. Literal
    # absolute inputs are still checked; no opaque program is called safe.
    parts = [(text, '', '')] if statements is None else [
        (text[tokens[0][0]:tokens[-1][1]], op, statements[i-1][1] if i else '')
        for i, (tokens, op) in enumerate(statements) if tokens]
    directories = {directory}
    readers = {'cat', 'head', 'tail', 'wc', 'grep', 'egrep', 'fgrep', 'rg', 'awk', 'gawk', 'sed',
               'less', 'more', 'strings', 'base64', 'od', 'xxd', 'cut', 'sort', 'uniq', 'cmp', 'diff',
               'sha256sum', 'sha512sum', 'md5sum', 'cksum'}
    for part, following, prior in parts:
        for command in danger.lex(part):
            for call in danger.unwrap(command):
                if 'remote' in call.flags:
                    continue
                paths = list(call.ins)
                if call.name in readers:
                    options = {'-e', '--regexp', '-f', '--file', '-m', '--max-count', '-A', '-B', '-C', '-g', '--glob'} if call.name in ('grep', 'egrep', 'fgrep', 'rg') else (
                        {'-n', '--lines', '-c', '--bytes'} if call.name in ('head', 'tail') else
                        {'-F', '-v', '-f'} if call.name in ('awk', 'gawk') else {'-e', '-f', '--expression', '--file'} if call.name == 'sed' else set())
                    values = danger._positionals(call.args, options)
                    expression = any(a in ('-e', '--regexp', '-f', '--file', '--expression') or a.startswith(('-e', '-f', '--regexp=', '--file=', '--expression=')) for a in call.args)
                    if call.name in ('grep', 'egrep', 'fgrep', 'rg', 'awk', 'gawk', 'sed') and not expression:
                        values = values[1:]
                    paths += values
                    paths += [call.args[i+1] for i, arg in enumerate(call.args[:-1]) if arg in ('-f', '--file')]
                    paths += [arg.split('=', 1)[1] for arg in call.args if arg.startswith('--file=')]
                    paths += [arg[2:] for arg in call.args if arg.startswith('-f') and len(arg) > 2]
                # resolve() already expanded real HOME references with shell
                # quotation intact. A remaining dollar is literal or unknown.
                if any(matches(path, current) for path in paths if '$' not in path for current in directories):
                    return True
                if landings and _landing_read(call, directories, landings, home):
                    return True
                if call.name == 'cd' and len(call.args) == 1 and not command.subst:
                    selected = {_credential_path(call.args[0], current, home) for current in directories}
                    selected.discard(None)
                    if prior in ('&&', '||', '|') or following in ('|', '&'):
                        directories |= selected
                    elif selected and (following == '&&' or all(os.path.isdir(p) for p in selected)):
                        directories = selected
                    else:
                        directories |= selected
    return False

COMMANDS = MappingProxyType({
    'agentj verify-owner': 'The owner verifies with a fingerprint that the step the Agent asked about is really theirs.',
    'agentj relay': 'Run one headless full-permission Claude Code / Codex job through the owner\'s Agents Relay key.',
    'agentj local relink': 'Restore one registered missing owner-custom Codex skill link without executing code.',
    "agentj api manage": "Change the owner-signed seat API contract, routing, caller keys or callbacks.",
    'agentj local record': 'Record exact owner-approved local patch/feature bytes without applying them.',
    'agentj provider default': 'Change the owner\'s default Codex / Claude Code model or effort from a turn the owner did not start.',
    'FriendsTellOnce': 'Send exactly one approved message to one fixed friend without widening the native sandbox.',
    'agentj mail workflow-grant': 'Create a durable delegation allowing a workflow to send mail to the owner.',
    'agentj automation grant': 'Create a durable grant letting one webhook / scheduled task mail listed third-party recipients.',
    'agentj hook owner-channel': 'Let one self-built webhook entry speak as the owner in the main conversation (R-0081).',
    'AuthRescue': 'Insert or replace AI account login credentials in the host settings.',
    'owner_hosts_set': 'Change cross-host trust and secret-routing peers.',
    'security_begin': 'Begin a paired-device or credential trust-root rotation.',
    'security_verify': 'Verify replacement device/key authority during rotation.',
    'security_retire': 'Retire an old trusted device/key during rotation.',
    'fr_set [op=owner-confirm-v3]': 'Bind another host as the same owner (scope v3 and v4 rounds; the version is inside the signed challenge).',
    'pk_peer_answer': 'Sponsor registration or replacement of another remote verification key.',
    'native_scheduler_control [scope!=user]': 'Authorize system-level scheduled-job control.',
    'host_write [kind=mail_set|mail_test, except mail_role_downgrade]': 'Insert or change mail credentials and forwarding routes; narrowing a role stays a signed tap.',
    'assist_grant': 'Grant a remote support agent temporary control of this host.',
    'assist_term_grant': 'Grant remote support access to an interactive terminal.',
    'seat_transfer': 'Move the trusted account seat to another host.',
    'keys.copy': 'Display a stored secret on the confirming remote (keys UI).',
    'keys.delete': 'Remove a stored credential (keys UI).',
    'terminal.enable': 'Grant a remote interactive terminal access (terminal security configuration).',
    'terminal.allow': 'Grant another remote terminal access (terminal security configuration).',
    'terminal.open': 'Unlock a stored-login terminal session for this remote.',
    'vault.share': 'Share a saved host login password with another remote.',
    'budget.set': 'Increase a spending safety limit (lowering a limit remains a signed tap).',
    'approval.set': 'Change the approval security policy.',
    'browser_grant': 'Grant time-limited access to one dedicated browser creator account.',
    'device.revoke': 'Remove a trusted remote from the paired device roster.',
    'passkey.reset': 'Replace the owner verification trust root.',
    'agentj secret send': 'Expose a secret to the confirming remote or an external destination.',
    'agentj secret request': 'Replace or insert a secret; prevent a stolen remote changing credentials.',
    'agentj secret grant': 'Authorize another host to handle owner secrets.',
    'pair_device': 'Add a remote with control over this host.',
    'agentj revoke': 'Remove a trusted remote.',
    'agentj unlink': 'Remove account/device trust.',
    'passphrase_reset': 'Replace the pairing password used to admit remotes.',
    'agentj config set <listed-security-key>': 'Change an explicitly enumerated trust, permission, credential-routing or installation setting.',
    'agentj goal grant': 'Change approval preauthorization for a task.',
    'agentj fn add': 'Register or replace an owner-selected high-risk function.',
    'agentj fn run': 'Execute an explicitly registered high-risk function.',
    'agentj fn remove': 'Remove a function from the owner-selected UV list.',
    'agentj secret run': 'Authorize a script to use a saved secret (first use per script content; later runs reuse the grant until revoked).',
})


# Explicit semantic configuration keys, not command/path/effect heuristics.
CONFIG_KEYS = MappingProxyType({
    **dict.fromkeys(('security.e2e','security.signed_approvals'), 'Change encrypted transport or signed-approval protection.'),
    **dict.fromkeys(('human.devices','human.remote_unbind'), 'Change paired-device trust or remote account control.'),
    **dict.fromkeys(('human.relay','human.web','human.fence'), 'Change the trusted relay/front-end endpoint or isolation boundary.'),
    **dict.fromkeys(('agent.working_root','agent.private_instructions_file','agent.session_mode','agent.isolation','agent.allow_docker'), 'Change agent filesystem/instruction authority, session ownership or sandbox scope.'),
    **dict.fromkeys(('channels.items','telegram.groups','telegram.private_domains','telegram.forward','telegram.owner_commands'), 'Change inbound identity/routing or who can issue owner commands.'),
    **dict.fromkeys(('proxy.https_env','proxy.http_env','proxy.no_proxy_env','proxy.https','proxy.http','proxy.no_proxy'), 'Redirect outbound authenticated service traffic or bypass its configured route.'),
    **dict.fromkeys(('updates.mode','updates.auto_install','updates.skill_categories'), 'Change permission for installing executable host or skill updates.'),
    **dict.fromkeys(('agent.default_agent','agent.default_agent_region'), 'Change whether the Default Agent may handle messages or where it processes them.'),
    'support.auto_submit': 'Send the Agent\'s support tickets without the owner\'s phone preview.',
})


def config_keys(changes):
    return [key for key in changes if isinstance(key,str) and (key.startswith('approval.') or key in CONFIG_KEYS)]


def entries():
    return ([{'command': command, 'reason': reason} for command, reason in COMMANDS.items()]
        + [{'command':'agentj tasks create --contract FILE','reason':'Only an explicitly declared large bank/crypto transfer; informational limit, no runtime enforcement.'}]
        + [{'command':'agentj config set approval.*','reason':'Change approval policy, expiry or preauthorization.'}]
        + [{'command':'agentj agent <harness> '+flag,'reason':reason} for flag,reason in (   # 0372: display rows; the gate is cli._scope_gate
            ('--unfenced','Turn Agent isolation off (as agent.isolation false; a change requires a running host). / 关掉 Agent 隔离（同 agent.isolation false；变更需主机在线）。'),
            ('--allow-docker','Turn Docker access on (as agent.allow_docker true; a never-paired host is exempt). / 打开 Docker 访问（同 agent.allow_docker true；从未配对的主机除外）。'))]
        + [{'command':'agentj config set '+key,'reason':reason} for key,reason in CONFIG_KEYS.items()])


_SHELL_OPS = ('bash', 'exec_command', 'shell_command', 'execute_command', 'shell')
def required(tool, tool_input=None, *, cwd=None, env=None, trigger=None):
    """Agent J's own commands that carry their own owner verification (UV). Nothing here reads a harness tool call:
    only the names of Agent J's own programs and their own requests."""
    if tool == 'agentj tasks create' and isinstance(tool_input, dict):
        return tool_input.get('purpose') == 'declared_large_transfer_creation'
    if tool in COMMANDS:
        return True
    if tool == 'agentj config' and isinstance(tool_input, dict):
        changes = tool_input.get('changes') or {}
        return isinstance(changes,dict) and bool(config_keys(changes))
    if tool == 'agentj mail send' and isinstance(tool_input, dict):
        return bool(tool_input.get('friend_handoff'))
    return False


# Closed control-file inventory. Templates, not arbitrary secret or service paths.
# Device records contain the WebAuthn public keys and counters (state.py F20).
STATE_FILES = (
    'config.json', 'settings.json', 'devices.json', 'removed.json', 'approver.json',
    'host_x25519.key', 'host_ed25519.key', 'cloud.json', 'estop.json',
    'owner-hosts.json', 'owner-hosts.revision', 'functions.json', 'goal.json',
    'approval-operation-once.sqlite3', 'approval-operation-once.sqlite3-wal',
    'approval-operation-once.sqlite3-shm',
    'runtime/isolation-choice.json', 'config-migrations/202611300386.json', 'approval_signers.json',
)
HARNESS_FILES = (
    ('claude', 'settings.json'), ('claude', 'settings.local.json'),
    ('codex', 'hooks.json'), ('codex', 'config.toml'),
    ('opencode', 'opencode.json'), ('opencode', 'opencode.jsonc'),
)


def host_environment(host):
    """Use the running controller's actual State, not a caller-selected root."""
    import os
    env = dict(os.environ)
    state = getattr(getattr(host, 'st', None), 'root', None)
    if state is not None:
        env['AGENTJ_STATE_DIR'] = str(state)
    return env


def protected_paths(*, cwd=None, env=None):
    """Concrete inventory owned by the host environment, never the tool input."""
    import os
    from pathlib import Path
    from .state_paths import state_dir
    env = os.environ if env is None else env
    home = Path(env.get('HOME') or Path.home())
    root = Path(env.get('AGENTJ_STATE_DIR') or state_dir())
    config = Path(env.get('XDG_CONFIG_HOME') or home / '.config')
    rows = [{'path': str(root / name), 'reason': 'Agent J trust and approval state'} for name in STATE_FILES]
    from .instance import current
    n = current(env)
    rows.append({'path': str(config / ('agentj' if n == 1 else 'agentj-' + str(n)) / 'config.json5'),
                 'reason': 'Agent J settings and approval configuration'})
    for family, name in HARNESS_FILES:
        base = (Path(env.get('CLAUDE_CONFIG_DIR') or home / '.claude') if family == 'claude' else
                Path(env.get('CODEX_HOME') or home / '.codex') if family == 'codex' else config / 'opencode')
        rows.append({'path': str(base / name), 'reason': 'Harness hooks and permissions configuration'})
        if cwd:
            directory = Path(cwd).resolve()
            for ancestor in (directory, *directory.parents):
                rows.append({'path': str(ancestor / ('.' + family) / name),
                             'reason': 'Inherited project harness hooks and permissions configuration'})
                if family == 'opencode':
                    rows.append({'path': str(ancestor / name),
                                 'reason': 'Inherited OpenCode project permissions configuration'})
    rows.append({'path': str(config / 'opencode/plugins/agentj-dispatch'), 'recursive': True,
                 'reason': 'Agent J generated OpenCode pre-tool plugin package'})
    rows.append({'path': str(config / 'opencode/plugins/agentj-shared.js'),
                 'reason': 'Agent J generated OpenCode pre-tool hook'})
    if cwd:
        directory = Path(cwd).resolve()
        for ancestor in (directory, *directory.parents):
            rows.append({'path': str(ancestor / '.opencode/plugins/agentj-dispatch'), 'recursive': True,
                         'reason': 'Agent J generated OpenCode pre-tool plugin package'})
            rows.append({'path': str(ancestor / '.opencode/plugins/agentj-shared.js'),
                         'reason': 'Agent J generated OpenCode pre-tool hook'})
    rows.append({'path': str(Path(__file__).resolve().parent), 'recursive': True,
                 'reason': 'Running Agent J package: installed hooks, control and verification implementation'})
    rows += [{'path': p, 'recursive': True, 'reason': 'Installed Agent J: venv, launchers, upgrade cache, service units'}
             for p in [str(root / 'upgrade-cache'), *self_paths(str(home), config=str(config))]]
    return rows


def self_paths(home=None, *, config=None):
    """Fable N1: the installed Agent J itself (real paths; a launcher / unit entry is not followed): the tool venv(s),
    `~/.local/bin` entries pointing into one, the upgrade uv, its systemd user units + drop-ins (macOS: LaunchAgents plists)."""
    import os
    import re
    import sys
    from . import instance
    r, j = os.path.realpath, os.path.join
    h = r(home or os.path.expanduser('~'))
    venvs = {r(j(h, '.local/share/uv/tools/agentj'))}
    if sys.prefix != sys.base_prefix and r(__file__).startswith(r(sys.prefix) + os.sep):
        venvs.add(r(sys.prefix))
    bindir = r(j(h, '.local/bin'))
    out = [j(bindir, 'agentj'), r(j(h, '.local/share/agentj/upgrade-bin'))]
    v = os.path.dirname(os.path.dirname(r(out[0])))
    if os.path.isfile(j(v, 'pyvenv.cfg')):
        venvs.add(v)
    try:
        names = sorted(os.listdir(bindir))[:512]
    except OSError:
        names = []
    for name in names:
        p = j(bindir, name)
        try:
            with open(p, 'rb') as f:
                head = f.read(256) if not os.path.islink(p) and os.path.isfile(p) else b''
        except OSError:
            head = b''
        if any(r(p).startswith(v + os.sep) or (head.startswith(b'#!') and v.encode() in head) for v in venvs):
            out.append(p)
    stems = {instance.service_name(n, o) for n in range(1, instance.MAX + 1) for o in ('linux', 'macos')}
    stems |= {x.replace('.host', '.rescue') if '.' in x else x + '-rescue' for x in stems} | {'agentjarvis', 'net.agentjarvis.host'}
    unit = r(j(config or (None if home else os.environ.get('XDG_CONFIG_HOME')) or j(h, '.config'), 'systemd/user'))
    out += [j(unit, 'agentj.service'), j(unit, 'agentj.service.d')]
    for d in (unit, r(j(h, '.local/share/systemd/user')), r(j(h, 'Library/LaunchAgents'))):
        try:
            out += [j(d, e) for e in sorted(os.listdir(d))[:4096]
                    if re.fullmatch(r'(.+)\.(?:service(?:\.d)?|plist)', e) and re.sub(r'\.(service(\.d)?|plist)$', '', e) in stems]
        except OSError:
            pass
    return sorted(venvs) + sorted(set(out), key=out.index)


def _resolved(path, cwd, *, lexical=False):
    import os
    if not isinstance(path, str) or not path or any(c in path for c in '$`*?['):
        return None
    path = os.path.expanduser(path)
    resolve = os.path.abspath if lexical else os.path.realpath
    return resolve(path if os.path.isabs(path) else os.path.join(cwd or os.getcwd(), path))


def protected_match(actuals, *, cwd=None, env=None):
    """The resolved paths in `actuals` that hit the protected inventory (also used by trash.put / trash.restore)."""
    return match_rows(actuals, protected_paths(cwd=cwd, env=env))


def match_rows(actuals, rows):
    """protected_match against given protected_paths rows (trash.inventory passes the union over environments)."""
    import os
    import stat
    lex = [os.path.join(os.path.realpath(os.path.dirname(r['path'])), os.path.basename(r['path'])) for r in rows]
    protected = [os.path.realpath(p) if os.path.islink(p) else p for p in lex] + lex
    trees = [os.path.realpath(r['path']) for r in rows if r.get('recursive')]
    inodes = set()
    for p in protected:
        try:
            st = os.stat(p)
            inodes.add((st.st_dev, st.st_ino))
        except OSError:
            pass
    hits = []
    for actual in actuals:
        if not actual:
            continue
        identity = False
        try:
            st = os.stat(actual)
            identity = (st.st_dev, st.st_ino) in inodes
            if not identity and st.st_nlink > 1 and not stat.S_ISDIR(st.st_mode):
                for tree in trees:
                    for directory, _, files in os.walk(tree, followlinks=False):
                        for filename in files:
                            try:
                                member = os.stat(os.path.join(directory, filename))
                                if (member.st_dev, member.st_ino) == (st.st_dev, st.st_ino):
                                    identity = True
                                    break
                            except OSError:
                                pass
                        if identity:
                            break
                    if identity:
                        break
        except OSError:
            pass
        if identity or any(actual == p or p.startswith(actual.rstrip(os.sep) + os.sep) for p in protected) or any(actual.startswith(p + os.sep) for p in trees):
            hits.append(actual)
    return sorted(set(hits))


