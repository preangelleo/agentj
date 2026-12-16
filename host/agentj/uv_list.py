"""Explicit Agent J command UV list. No shell/effect heuristics or source grants.

Each command executor calls Host.ask with its semantic command name. Native tools
(including Bash strings mentioning these commands) follow the harness; the actual
Agent J executor owns the fresh UV check.
"""
from types import MappingProxyType

CREDENTIAL_READ_REASON = 'credential_file_read_forbidden'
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
# 0313-secret-run: the sanctioned way for a script to use a saved secret (appended to every credential refusal)
RUN_ZH = '脚本要用已存的密钥：agentj secret run --name <变量名> -- <解释器> <脚本>（首次一张卡，之后免卡，Agent 看不到值）。'
RUN_EN = ('A script that needs a saved secret: agentj secret run --name <NAME> -- <interpreter> <script> (one card the '
          'first time, then none; the Agent never sees the value).')
SECRET_RUN_HINT = RUN_ZH + ' / ' + RUN_EN
CREDENTIAL_READ_HINT = ('凭据文件不能由工具直接读取（包括计数）。请走既有凭据入口按名称使用；'
                        '给主人交付秘密请用 agentj secret send，它会单独核验。 / '
                        'Tools cannot directly read credential files, including counts. Use the configured credential '
                        'entry by name; owner secret delivery uses agentj secret send with its own verification. '
                        + SECRET_RUN_HINT)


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
                    if rule_mode('r0319_landing_read') == 'shadow':
                        _log_would_block(host, 'r0319_landing_read', tool, CREDENTIAL_READ_REASON, detail=call.name or '')
                    else:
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
    'agentj relay': 'Run one headless full-permission Claude Code / Codex job through the owner\'s Agents Relay key.',
    'agentj local relink': 'Restore one registered missing owner-custom Codex skill link without executing code.',
    "agentj api manage": "Change the owner-signed seat API contract, routing, caller keys or callbacks.",
    'agentj local record': 'Record exact owner-approved local patch/feature bytes without applying them.',
    'agentj provider default': 'Change the owner\'s default Codex / Claude Code model or effort from a turn the owner did not start.',
    'FriendsTellOnce': 'Send exactly one approved message to one fixed friend without widening the native sandbox.',
    'agentj mail workflow-grant': 'Create a durable delegation allowing a workflow to send mail to the owner.',
    'agentj automation grant': 'Create a durable grant letting one webhook / scheduled task mail listed third-party recipients.',
    'agentj unlock-self': 'Open Agent J\'s own program files to the Agent for a limited time (owner unlock; chairman 2026-12-15).',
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


CHARGE_COMMANDS = MappingProxyType({
    'agentj local relink': 'Restore one registered missing owner-custom Codex skill link without executing code.',
    'agentj local record': 'Record exact owner-approved local patch/feature bytes without applying them.',
    'stripe': (('charges', 'create'), ('charges', 'capture'),
               ('payment_intents', 'create'), ('payment_intents', 'confirm'), ('payment_intents', 'capture'),
               ('invoices', 'pay'), ('subscriptions', 'create'), ('payouts', 'create'), ('transfers', 'create'),
               ('topups', 'create'), ('refunds', 'create')),
    'cast': (('send',), ('publish',)),                                    # Foundry: sign + broadcast a transaction
    'solana': (('transfer',),),
    'spl-token': (('transfer',),),
    'bitcoin-cli': (('send',), ('sendall',), ('sendtoaddress',), ('sendmany',), ('sendrawtransaction',)),
    'lncli': (('sendpayment',), ('payinvoice',), ('sendcoins',), ('sendmany',)),
    'aptos': (('account', 'transfer'),),
    'sui': (('client', 'pay'), ('client', 'pay-sui'), ('client', 'pay-all-sui'), ('client', 'transfer-sui'),
            ('client', 'transfer')),
})
# `stripe post <path>`: the same Stripe effects through the generic API verb (exact /v1 resource paths only).
STRIPE_POST_CREATE = frozenset({'charges', 'payment_intents', 'subscriptions', 'payouts', 'transfers', 'topups', 'refunds'})
STRIPE_POST_ACTION = frozenset({('charges', 'capture'), ('payment_intents', 'confirm'), ('payment_intents', 'capture'),
                                ('invoices', 'pay')})
_SHELL_OPS = ('bash', 'exec_command', 'shell_command', 'execute_command', 'shell')
GIT_CONFIG_READ_UV = 'Git configuration values require fresh owner verification.'


def git_config_read(tool, inp, *, trigger=None):
    """Find Git config value-list operations in native shell parameters."""
    import shlex
    from . import danger, policy_registry
    if not isinstance(tool, str) or not isinstance(inp, dict):
        return False
    operation = policy_registry.harness_tool(tool).rsplit('__', 1)[-1].rsplit('.', 1)[-1].lower()
    if operation not in _SHELL_OPS + ('monitor',):
        return False
    text = inp.get('command', inp.get('cmd', ''))
    if isinstance(text, list):
        text = shlex.join(str(word) for word in text)
    if not isinstance(text, str):
        return False
    for command in danger.lex(text):
        for call in danger.unwrap(command):
            if call.name == 'git' and 'remote' not in call.flags and danger.git_config_value_list(call.args):
                if trigger is not None:
                    trigger.append(shlex.join([call.name, *call.args]))
                return True
    return False


def _stripe_post(words):
    if len(words) < 2 or words[0] != 'post':
        return False
    segments = words[1].split('?', 1)[0].strip('/').split('/')
    if not segments or segments[0] != 'v1':
        return False
    return ((len(segments) == 2 and segments[1] in STRIPE_POST_CREATE)
            or (len(segments) == 4 and (segments[1], segments[3]) in STRIPE_POST_ACTION))


def _charge_call(name, args):
    import os
    program = os.path.basename(name or '')
    shapes = CHARGE_COMMANDS.get(program)
    if not shapes:
        return None
    end = args.index('--') if '--' in args else len(args)
    if '--help' in args[:end] or '-h' in args[:end]:      # help only as an option; after `--` it is an operand
        return None
    # Positional words in order; `skippable` = may be the value of the bare flag right before it
    # (`stripe --api-key K charges create`, `stripe charges --api-key K create`, `sui client --client.config c pay-sui`).
    # A shape word may skip only such values, never an ordinary positional (`bitcoin-cli help sendtoaddress`).
    positional = []
    for i, a in enumerate(args):
        if i == end:
            continue
        if i > end:
            positional.append((a, False))
        elif not a.startswith('-'):
            prev = args[i - 1] if i else ''
            positional.append((a, prev.startswith('-') and '=' not in prev and prev != '--'))

    def match(shape, k=0):
        """Index after `shape` matched from positional k (skipping flag values only), or None."""
        for word in shape:
            while k < len(positional) and positional[k][0] != word:
                if not positional[k][1]:
                    return None
                k += 1
            if k >= len(positional):
                return None
            k += 1
        return k

    for shape in shapes:
        if match(shape) is not None:
            return program + ' ' + ' '.join(shape)
    if program == 'stripe':
        k = match(('post',))
        while k is not None and k < len(positional) and positional[k][1] and not positional[k][0].startswith('/'):
            k += 1
        if k is not None and k < len(positional) and _stripe_post(['post', positional[k][0]]):
            return 'stripe post ' + positional[k][0].split('?', 1)[0]
    return None


def charge_command(tool, tool_input):
    """The CHARGE_COMMANDS shape a shell tool call runs ('stripe charges create'), or None. Never reads model text other
    than the command itself; an unparseable command is not guessed at (it stays the off-list decision)."""
    from . import danger, policy_registry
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
        for command in danger.lex(text):
            for call in danger.unwrap(command):
                hit = _charge_call(call.name, list(call.args))
                if hit:
                    return hit
    except Exception:  # noqa: BLE001 — a parser failure is not a charge claim; the off-list rules still apply
        return None
    return None


IRREVERSIBLE = MappingProxyType({
    'rm -r <home|/|/home>': 'Recursively delete the home directory, the filesystem root or /home (no trashbin holds it).',
    'dd of=/dev/…': 'Overwrite a block device.',
    'mkfs': 'Format a filesystem.',
    'wipefs -a': 'Erase filesystem / partition signatures.',
    'fdisk': 'Edit a partition table (listing excluded).',
    'parted': 'Edit a partition table (print / list excluded).',
    'SQL DROP/TRUNCATE': 'Drop a database / table or truncate it (sqlite3 psql mysql … or a non-local wrangler d1 execute).',
    'git push --force': 'Rewrite remote history.',
    'credential delivery': 'Send credential-shaped data in a curl HTTP request.',
    'overwrite credential file': 'Replace or truncate a listed credential file (credential_paths) with Write / cp / mv / '
                                 'install / truncate / shred.',
})
_IR_SQL_CLIENTS = frozenset({'sqlite3', 'psql', 'mysql', 'mariadb', 'duckdb', 'clickhouse-client'})
_IR_DEV_SAFE = ('/dev/null', '/dev/zero', '/dev/stdout', '/dev/stderr', '/dev/tty', '/dev/fd/')
_IR_GIT_VALUE_OPTS = frozenset({'-C', '-c', '--git-dir', '--work-tree', '--namespace', '--exec-path'})
_IR_SQL = None


def _ir_sql(text):
    global _IR_SQL
    if _IR_SQL is None:
        import re
        _IR_SQL = re.compile(r'\b(?:drop\s+(?:table|database|schema)|truncate(?:\s+table)?\s+[A-Za-z_"`\[])', re.I)
    return isinstance(text, str) and _IR_SQL.search(text) is not None


def _ir_short(args, letters):
    """A short-option cluster (before `--`) holding any of `letters`."""
    end = args.index('--') if '--' in args else len(args)
    return any(len(a) > 1 and a[0] == '-' and a[1] != '-' and a[1:].isalpha() and any(ch in a[1:] for ch in letters)
               for a in args[:end])


def _ir_home(word, home):
    for prefix in ('${HOME}', '$HOME', '~'):
        if word == prefix or word.startswith(prefix + '/'):
            return home + word[len(prefix):]
    return word


def _ir_call(c, home):
    """IRREVERSIBLE label of one unwrapped call, or None."""
    import os
    from . import danger
    name, args = os.path.basename(c.name or ''), list(c.args)
    end = args.index('--') if '--' in args else len(args)
    head = args[:end]
    if 'remote' in c.flags:
        return None
    if name == 'curl' and any(a.lower().startswith(('https://', 'http://', '--url=https://', '--url=http://'))
                              for a in args):
        # Inspect literal operands only. No variable expansion, credential lookup or destination in the card label.
        from . import peer_guard, privacy
        if privacy.secret_at(' '.join(args), kinds=peer_guard.CRED_KINDS - {'high_entropy'}):
            return 'credential delivery'
    if name == 'rm' and (_ir_short(args, 'rR') or '--recursive' in head):
        roots = {'/', '/home', os.path.normpath(home)} if home else {'/', '/home'}
        for t in danger._positionals(args):
            t = _ir_home(t, home)
            if t in ('/', '/*'):
                return 'rm -r <home|/|/home>'
            t = t[:-2] if t.endswith('/*') else t
            if t and os.path.normpath(t) in roots:
                return 'rm -r <home|/|/home>'
        return None
    if name == 'git':
        k = 0
        while k < len(args) and args[k].startswith('-'):
            k += 2 if args[k] in _IR_GIT_VALUE_OPTS else 1
        rest = args[k:]
        if rest[:1] == ['push']:
            a = rest[1:]
            if '--dry-run' in a or '-n' in a:
                return None
            if any(x.startswith('--force') or (x.startswith('+') and len(x) > 1)
                   or (len(x) > 1 and x[0] == '-' and x[1] != '-' and 'f' in x[1:]) for x in a):
                return 'git push --force'
        return None
    if name == 'dd':
        return 'dd of=/dev/…' if any(a.startswith('of=/dev/') and not a[3:].startswith(_IR_DEV_SAFE) for a in args) else None
    if name == 'mkfs' or name.startswith('mkfs.'):
        return 'mkfs' if danger._positionals(args) and not any(a in ('-V', '--version', '-h', '--help') for a in head) else None
    if name == 'wipefs':
        if '-n' in head or '--no-act' in head or _ir_short(args, 'n'):
            return None
        if _ir_short(args, 'ao') or any(a in ('--all', '--offset') or a.startswith('--offset=') for a in head):
            return 'wipefs -a'
        return None
    if name == 'fdisk':
        if (_ir_short(args, 'lsxhV') or any(a in ('--list', '--getsz', '--list-details', '--help', '--version')
                                            for a in head)):
            return None
        return 'fdisk' if danger._positionals(args, {'-b', '-c', '-C', '-H', '-S', '-u', '-L', '-w', '-W', '-t'}) else None
    if name == 'parted':
        if _ir_short(args, 'lhv') or any(a in ('--list', '--help', '--version') for a in head):
            return None
        pos = danger._positionals(args, {'-a', '--align'})
        read = {'print', 'p', 'unit', 's', 'b', 'mb', 'gb', 'mib', 'gib', 'free', 'list', 'all', 'help', 'version'}
        if len(pos) >= 2 and all(w.lower() in read for w in pos[1:]):
            return None
        return 'parted' if len(pos) >= 2 else None          # `parted /dev/sda` alone is interactive: the harness decides
    if name in _IR_SQL_CLIENTS:
        return 'SQL DROP/TRUNCATE' if any(_ir_sql(a) for a in args) else None
    if name in ('wrangler', 'npx', 'bunx', 'pnpx'):
        pos = danger._positionals(args)
        if 'd1' in pos and 'execute' in pos and '--local' not in head and any(_ir_sql(a) for a in args):
            return 'SQL DROP/TRUNCATE'
        return None
    return None


def _ir_credential_overwrite(tool, inp, operation, cwd, env, host=None):
    """Write / cp / mv / install destination, truncate / shred operand = a listed credential file (literal paths)."""
    import os
    from . import danger
    home = (env or {}).get('HOME') or os.path.expanduser('~')
    try:
        listed = {os.path.realpath(p) for p in credential_paths(host, env=env or dict(os.environ))}
    except Exception:  # noqa: BLE001 — an inventory failure adds nothing (the off-list rules still apply)
        return None
    if not listed:
        return None

    def hit(word, here):
        if not isinstance(word, str) or not word:
            return False
        p = _ir_home(word, home)
        if any(ch in p for ch in '$`*?['):
            return False
        p = p if os.path.isabs(p) else os.path.join(here or os.getcwd(), p)
        return os.path.realpath(p) in listed
    if operation in ('write', 'write_file', 'create_file'):
        return 'overwrite credential file' if any(hit(inp.get(k), cwd) for k in ('file_path', 'filePath', 'path')) else None
    if operation not in _SHELL_OPS:
        return None
    text = inp.get('command', inp.get('cmd', ''))
    if isinstance(text, list):
        import shlex
        text = shlex.join(str(w) for w in text)
    if not isinstance(text, str):
        return None
    here = _resolved(inp['workdir'], cwd) if isinstance(inp.get('workdir'), str) else cwd
    for command in danger.lex(text):
        for c in danger.unwrap(command):
            if 'remote' in c.flags:
                continue
            name, args = os.path.basename(c.name or ''), list(c.args)
            pos = danger._positionals(args, {'-t', '--target-directory', '-m', '--mode', '-o', '--owner', '-g',
                                             '--group', '-s', '--size', '-n', '--iterations'})
            if name == 'cd' and len(pos) == 1:
                here = _resolved(_ir_home(pos[0], home), here) or here
            elif name in ('cp', 'mv', 'install') and len(pos) >= 2 and not any(
                    a in ('-t', '--target-directory') or a.startswith('--target-directory=') for a in args):
                if hit(pos[-1], here):
                    return 'overwrite credential file'
            elif name in ('truncate', 'shred') and any(hit(w, here) for w in pos):
                return 'overwrite credential file'
    return None


def irreversible_command(tool, tool_input, *, cwd=None, env=None, host=None):
    """The IRREVERSIBLE label a tool call runs, or None. Parsed argv only; an unparseable command is not guessed at."""
    import os
    from . import danger, policy_registry
    if not isinstance(tool, str) or not isinstance(tool_input, dict):
        return None
    operation = policy_registry.harness_tool(tool).rsplit('__', 1)[-1].rsplit('.', 1)[-1].lower()
    env = dict(os.environ) if env is None else env
    try:
        if operation not in _SHELL_OPS:
            return _ir_credential_overwrite(tool, tool_input, operation, cwd, env, host)
        text = tool_input.get('command', tool_input.get('cmd', ''))
        if isinstance(text, list):
            import shlex
            text = shlex.join(str(w) for w in text)
        if not isinstance(text, str) or not text.strip():
            return None
        home = env.get('HOME') or os.path.expanduser('~')
        for command in danger.lex(text):
            for call in danger.unwrap(command):
                hit = _ir_call(call, home)
                if hit:
                    return hit
                if (os.path.basename(call.name or '') in _IR_SQL_CLIENTS and 'remote' not in call.flags
                        and any(_ir_sql(d[2]) for d in command.docs)):
                    return 'SQL DROP/TRUNCATE'
        return _ir_credential_overwrite(tool, tool_input, operation, cwd, env, host)
    except Exception:  # noqa: BLE001 — a parser failure is not a claim; the off-list rules still apply
        return None


def fingerprint_command(tool, tool_input, *, cwd=None, env=None, host=None):
    """CHARGE_COMMANDS or IRREVERSIBLE hit of an off-list call, or None (ADR-0308-fingerprint-scope)."""
    return charge_command(tool, tool_input) or irreversible_command(tool, tool_input, cwd=cwd, env=env, host=host)


FINGERPRINT_SOURCES = frozenset({'owner_remote', 'owner_terminal', 'owner_channel', 'busy_dispatch', 'host_heartbeat', 'goal_step'})


def required(tool, tool_input=None, *, cwd=None, env=None, trigger=None):
    """Explicit operations and protected native operands require UV. Capture the matching display evidence if requested."""
    if git_config_read(tool, tool_input, trigger=trigger):
        return True
    targets = protected_targets(tool, tool_input, cwd=cwd, env=env)
    if targets:
        if trigger is not None:
            trigger.extend(targets)
        return True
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


def write_targets(tool, inp, *, cwd=None, agentj_only=False, lexical=False, dirs=None):
    """Extract filesystem operands, never infer danger from command names.

    Unknown programs/expansions add no targets and retain native policy. This is
    an operand adapter, not confinement of arbitrary runtime code.
    """
    from . import danger, static_shell, policy_registry
    import os
    import re
    inp = inp if isinstance(inp, dict) else {}
    tool = policy_registry.harness_tool(tool)
    operation = tool.rsplit('__', 1)[-1].rsplit('.', 1)[-1]
    if operation in ('exec_command', 'shell_command', 'execute_command') and isinstance(inp.get('workdir'), str):
        cwd = _resolved(inp['workdir'], cwd) or cwd
    tool = {'exec_command':'Bash', 'shell_command':'Bash', 'execute_command':'Bash', 'bash':'Bash',
            'write':'Write', 'edit':'Edit', 'apply_patch':'apply_patch'}.get(operation, tool)
    paths, agentj = [], []
    if tool in ('Write', 'Edit', 'MultiEdit', 'NotebookEdit', 'Delete'):
        paths += [inp[k] for k in ('file_path', 'path', 'notebook_path') if isinstance(inp.get(k), str)]
    elif tool in ('apply_patch', 'ApplyPatch'):
        patch = inp.get('patch', inp.get('input', inp.get('command', '')))
        paths += re.findall(r'^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$', str(patch), re.M)
    elif tool == 'Bash':
        text = inp.get('command', inp.get('cmd', ''))
        if isinstance(text, list):
            text = ' '.join(text)
        if not isinstance(text, str):
            return []
        # Only the current host HOME is a known environment binding.
        import shlex
        text = static_shell.resolve('HOME=' + shlex.quote(os.path.expanduser('~')) + ';\n' + text)
        directory = cwd
        prev = None
        docs = danger.heredocs(text)[1]
        paths += [(p, cwd) for kind, body, _ in docs if kind.startswith('code:python') for p in _python_targets(body)]
        for command in danger.lex(text):
            paths += [(p, directory) for p in command.outs + [r for r in command.redirs if r not in command.ins]]   # review L2: an out is never dropped
            for c in danger.unwrap(command):
                if 'remote' in c.flags:
                    continue
                paths += [(p, directory) for p in c.redirs if p not in c.ins]
                for p in _more_targets(c, directory, prev, docs, command):     # (0, dir): extraction / search roots
                    (paths if dirs is None or not isinstance(p, tuple) else dirs).append((p[1] if isinstance(p, tuple) else p, directory))
                args = c.args
                pos = danger._positionals(args, {'-t', '--target-directory'})
                if c.name == 'cd' and len(pos) == 1:
                    directory = _resolved(pos[0], directory) or directory
                elif c.name in ('rm', 'unlink', 'rmdir', 'touch', 'truncate', 'tee', 'chmod', 'chown'):
                    paths += [(p, directory) for p in pos]
                elif c.name in ('cp', 'mv', 'ln', 'install'):
                    dest = next((args[i+1] for i, a in enumerate(args[:-1]) if a in ('-t', '--target-directory')), None)
                    dest = next((a.split('=', 1)[1] for a in args if a.startswith('--target-directory=')), dest)
                    if c.name in ('mv', 'ln'):
                        paths += [(p, directory) for p in (pos if dest else pos[:-1])]
                    target = dest or (pos[-1] if pos else None)
                    if target:
                        actual = _resolved(target, directory)
                        if actual and os.path.isdir(actual) and not any(a in ('-T', '--no-target-directory') for a in args):
                            paths += [(os.path.join(actual, os.path.basename(p)), directory) for p in (pos if dest else pos[:-1])]
                        else:
                            paths.append((target, directory))
                elif _agentj_args(c.name, args) is not None:
                    agentj += [(p, directory) for p in _agentj_targets(_agentj_args(c.name, args))]
                elif c.name in ('python', 'python3', 'python2') and '-c' in args:
                    index = args.index('-c')
                    if index + 1 < len(args):
                        paths += [(p, directory) for p in _python_targets(args[index + 1])]
                elif c.name in ('sed', 'perl') and any(a == '--in-place' or a.startswith('--in-place=') or re.match(
                        r'-(?![MmI-])[A-Za-z0-9]*i', a) for a in args):
                    files = danger._positionals(args, {'-e', '-f', '--expression', '--file'})
                    if not any(a in ('-e', '-f', '--expression', '--file') or a.startswith(('-e', '-f', '--expression=', '--file=')) for a in args):
                        files = files[1:]
                    paths += [(p, directory) for p in files]
            prev = command
    paths = agentj if agentj_only else paths + agentj
    resolved = []
    import glob
    for item in paths:
        p, directory = item if isinstance(item, tuple) else (item, cwd)
        if not isinstance(p, str):
            continue
        if any(c in p for c in '*?[') and not any(c in p for c in '$`'):
            pattern = os.path.expanduser(p)
            if not os.path.isabs(pattern):
                pattern = os.path.join(directory or os.getcwd(), pattern)
            for match in glob.iglob(pattern):
                if lexical:
                    resolved.append(os.path.abspath(match))
                resolved.append(os.path.realpath(match))
        else:
            if lexical:
                resolved.append(_resolved(p, directory, lexical=True))
            resolved.append(_resolved(p, directory))
    return resolved


def protected_targets(tool, inp=None, *, cwd=None, env=None, host=None):
    """Resolved identity, ancestor replacement and hardlink aliases count equally. 0319: an extraction / search root
    hits only an existing row outside the project; a program text naming a protected path (_script_hits) counts too."""
    import os
    dirs, rows = [], protected_paths(cwd=cwd, env=env)
    hits = match_rows(write_targets(tool, inp, cwd=cwd, dirs=dirs), rows)
    keep = [r for r in rows if not r['reason'].startswith('Inherited') and os.path.lexists(r['path'])] if dirs else []
    hits += match_rows([_resolved(p, d) for p, d in dirs], keep) if dirs else []
    sh = _script_hits(tool, inp, cwd, rows, env)
    if sh:
        if rule_mode('r0319_script_hits') == 'shadow':
            _log_would_block(host, 'r0319_script_hits', tool, 'self_protect', detail=f'hits={len(sh)}')
        else:
            hits += sh
    return sorted(set(hits))


def _script_hits(tool, inp, cwd, rows, env):
    """0319 S1: an interpreter's inline / stdin program or script file (<= 256 KB), a shell script or a #! file run by
    path, naming a protected path (also ~/... $HOME/...) literally. Harness configuration rows keep named operands only."""
    import os
    import re
    import shlex
    from . import danger, static_shell, policy_registry
    inp = inp if isinstance(inp, dict) else {}
    if policy_registry.harness_tool(tool).rsplit('__', 1)[-1].rsplit('.', 1)[-1] not in _SHELL_OPS + ('Bash',):
        return []
    text = inp.get('command', inp.get('cmd', ''))
    text = ' '.join(map(str, text)) if isinstance(text, list) else text if isinstance(text, str) else ''
    cwd = _resolved(inp['workdir'], cwd) or cwd if isinstance(inp.get('workdir'), str) else cwd
    home = os.path.realpath((env or os.environ).get('HOME') or os.path.expanduser('~'))
    text = static_shell.resolve('HOME=' + shlex.quote(home) + ';\n' + text)
    bodies = []
    for command in danger.lex(text):
        for c in danger.unwrap(command):
            pos = danger._positionals(c.args, {'-W', '-X', '-r', '--require', '-I', '-M', '-o', '-O'})
            if c.name == 'cd' and len(pos) == 1:
                cwd = _resolved(pos[0], cwd) or cwd
            elif re.fullmatch(_INTERPS, c.name):
                bodies += [text] + [_small(p, cwd) for p in pos[:1] if '-m' not in c.args]
            elif c.name in ('sh', 'bash', 'dash', 'zsh', 'ksh', 'fish', 'source', '.'):
                bodies += [_small(p, cwd) for p in pos[:1]] + [text] * bool(c.flags & {'piped_shell', 'heredoc', 'piped'} or not pos)
            elif c.raw and '/' in c.raw[0] and _small(c.raw[0], cwd).startswith('#!'):
                bodies.append(_small(c.raw[0], cwd))
    hits = []
    for r in rows if any(bodies) else []:
        for p in {r['path'], os.path.realpath(r['path'])} if not r['reason'].startswith(('Harness', 'Inherited')) else ():
            rel = re.escape(p[len(home) + 1:]) if p.startswith(home + os.sep) else None
            rx = r'(?:(?<![\w.\-/])' + re.escape(p) + (r'|(?:(?<=[~}\'"`])/|(?<=HOME)/|(?<=[\'"`]))' + rel if rel else '') + r')(?![\w.\-])'
            if any(re.search(rx, b) for b in bodies):
                hits.append(os.path.realpath(r['path']))
    return hits


def native_verification_required(tool, inp, *, cwd=None, env=None):
    return git_config_read(tool, inp) or bool(protected_targets(tool, inp, cwd=cwd, env=env))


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


_PY_FLAGS = r'[bBdEiIOqsSuvRP]'


def _agentj_args(name, args):
    """The argv after the program for `agentj …` / `python[3] [flags] -m agentj[.cli] …` (closed shapes), else None.
    Security r2 H1/L2: interpreter flags before `-m` (-I -B -E -s -S -u -O -OO, -X opt, -W arg, grouped like -IB / -Im)
    and `--instance N` / `--instance=N` anywhere before a bare `--` (instance.split_argv semantics, without its number
    check: a bad number makes the CLI itself exit) are taken out, so the verb is the verb the CLI will run."""
    import re
    if name == 'agentj':
        rest = list(args)
    elif re.fullmatch(r'python[0-9.]*', name or ''):
        rest, i = None, 0
        while i < len(args):
            a = args[i]
            if a in ('-X', '-W'):
                i += 2
                continue
            if a.startswith(('-X', '-W')):
                i += 1
                continue
            m = re.fullmatch('-(' + _PY_FLAGS + '*)m(.*)', a)
            if m:
                mod, j = (m.group(2), i + 1) if m.group(2) else ((args[i + 1] if i + 1 < len(args) else ''), i + 2)
                if mod in ('agentj', 'agentj.cli'):
                    rest = list(args[j:])
                break
            if re.fullmatch('-' + _PY_FLAGS + '+', a):
                i += 1
                continue
            break
        if rest is None:
            return None
    else:
        return None
    out, i = [], 0
    while i < len(rest):
        x = rest[i]
        if x == '--':
            out += rest[i:]
            break
        if x == '--instance':
            i += 2
            continue
        if x.startswith('--instance='):
            i += 1
            continue
        out.append(x)
        i += 1
    return out


AGENTJ_DELETE_REASON = 'agentj_delete_protected'
AGENTJ_DELETE_HINT = ('Agent J：这是受保护的控制 / 凭据文件，Agent J 不会移动它；确实要删，由主人在本机自己删除。这次没有执行。 / '
                      'Agent J: protected control/credential file: Agent J will not move it; the owner removes it '
                      'locally. Not run.')


def agentj_delete_refusal(tool, inp, *, cwd=None):
    """Security r2 H1/H2/L3: the fixed deny text when an `agentj delete|rm|trash … <paths>` / `agentj trash restore <id>`
    operand hits what trash.guard refuses (protected / credential inventory, an Agent J state root, HOME) — the hook
    denies it outright (no card: put()/restore() would refuse it after an approval anyway). None otherwise. The
    inventory is trash.inventory(): the passwd-home environment of every instance plus the caller's own."""
    targets = [t for t in write_targets(tool, inp, cwd=cwd, agentj_only=True) if t]
    if not targets:
        return None
    from . import trash
    from .state_paths import trash_path
    base = trash_path()
    for t in targets:
        try:
            trash.guard(t, base, cwd=cwd)
        except trash.Refused as r:
            if str(r) in ('protected', 'credential', 'state_dir', 'home'):
                return AGENTJ_DELETE_HINT
    return None


def _agentj_targets(argv):
    """0.30.8 security r1 H1: `agentj delete|rm <paths>`, `agentj trash [--] <paths>` and `agentj trash restore <id>`
    (the entry's recorded original path; trash.restore re-validates it itself) are filesystem writes like `rm`/`mv`."""
    words = [a for a in argv if a != '--json']
    if not words:
        return []
    verb, rest = words[0], words[1:]
    if verb in ('delete', 'rm'):
        if '--' in rest:
            i = rest.index('--')
            return [a for a in rest[:i] if not a.startswith('-')] + rest[i + 1:]
        return [a for a in rest if not a.startswith('-')]
    if verb != 'trash' or not rest:
        return []
    from . import trash
    if rest[0] == '--':
        return rest[1:]
    if rest[0] == 'restore':
        return [p for p in (trash.original_path(e) for e in rest[1:]) if p]
    if rest[0] in trash.ACTIONS:
        return []
    return rest


def _python_targets(program):
    """Literal Python filesystem operands only; no evaluation or opaque fallback."""
    import ast
    try:
        tree = ast.parse(program)
    except (SyntaxError, ValueError):
        return []
    def literal(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.Call) and isinstance(node.func, (ast.Name, ast.Attribute)):
            name = node.func.id if isinstance(node.func, ast.Name) else node.func.attr
            if name == 'Path' and len(node.args) == 1:
                return literal(node.args[0])
        return None
    paths = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = node.func.id if isinstance(node.func, ast.Name) else node.func.attr if isinstance(node.func, ast.Attribute) else ''
        args = [literal(a) for a in node.args]
        if name == 'open':
            receiver = literal(node.func.value) if isinstance(node.func, ast.Attribute) else None
            filename = receiver or (args[0] if args else next((literal(k.value) for k in node.keywords if k.arg == 'file'), None))
            modes = args if receiver else args[1:]
            mode = modes[0] if modes else next((literal(k.value) for k in node.keywords if k.arg == 'mode'), 'r')
            if isinstance(mode, str) and any(c in mode for c in 'wax+'):
                paths.append(filename)
        elif isinstance(node.func, ast.Attribute):
            receiver = literal(node.func.value)
            if receiver and name in ('write_text', 'write_bytes', 'unlink', 'rmdir', 'touch', 'chmod', 'rename', 'replace', 'symlink_to', 'hardlink_to'):
                paths.append(receiver)
                if name in ('rename', 'replace'):
                    paths += args[:1]
            elif isinstance(node.func.value, ast.Name) and node.func.value.id in ('os', 'shutil'):
                if name in ('remove', 'unlink', 'rmdir', 'rmtree', 'chmod'):
                    paths += args[:1]
                elif name in ('rename', 'replace', 'move'):
                    paths += args[:2]
                elif name in ('symlink', 'link', 'copy', 'copy2', 'copyfile', 'copytree'):
                    paths += args[1:2]
    return [p for p in paths if p is not None]


# 0319 S1 / Fable N2: write operands of the less common writers. Only real operands; unknown shapes add nothing.
_W_LINE = r'(?m)^[ \t:]*[0-9,.$%\'+;-]*[ \t]*(?:wq?|W|write|x|xit|sav(?:eas)?|up(?:date)?)!?[ \t]+([^\s|"\']+)'
_READ_ONLY = frozenset({'cat', 'head', 'tail', 'grep', 'rg', 'ls', 'wc', 'file', 'stat', 'du', 'md5sum', 'sha1sum',
                        'sha256sum', 'echo', 'printf', 'diff', 'cmp', 'readlink', 'realpath', 'test', '['})
_SQL_READ = r'\s*(?:select|explain|pragma\s+\w+|\.(?:schema|tables|indexes|dump|mode \w+|headers \w+))\b[^;]*;?\s*'
_INTERPS = r'(?:python[0-9.]*|pypy3?|node|nodejs|deno|bun|perl|ruby|php|osascript)'


def _opt(args, short=None, *longs):
    """Values of `-o V`, `-oV`, `-xyo V` (short cluster) and `--long V` / `--long=V`."""
    out = []
    for i, a in enumerate(args):
        nxt = args[i + 1] if i + 1 < len(args) else None
        if a in longs:
            out.append(nxt)
        elif a.startswith(tuple(x + '=' for x in longs)):
            out.append(a.split('=', 1)[1])
        elif short and a[:1] == '-' and a[1:2] not in ('-', '') and short in a[1:]:
            rest = a[a.index(short, 1) + 1:]
            out.append(rest or nxt)
    return [v for v in out if v and v != '-']


def _sed_w(script):
    """File names of sed `w` / `W` commands and the `s///w` flag (GNU syntax; the name runs to the end of the line)."""
    out, i, n = [], 0, len(script)
    while i < n:
        c = script[i]
        i += 1
        if c in '/\\':                                   # an address regex: /re/ or \cREc
            d = c if c == '/' else script[i:i + 1]
            i += c == '\\'
            while i < n and script[i] != d:
                i += 1 + (script[i] == '\\')
            i += 1
        elif c in 'sy' and i < n:
            d, k = script[i], 0
            i += 1
            while i < n and k < 2:
                k += script[i] == d
                i += 1 + (script[i] == '\\')
            while c == 's' and i < n and script[i] in 'gpiImMe0123456789':
                i += 1
            if c == 's' and script[i:i + 1] == 'w':
                c, i = 'w', i + 1
        if c in 'wWaicrRe:':                             # the rest of the line is a file name / text
            j = script.find('\n', i)
            j = n if j < 0 else j
            if c in 'wW':
                out.append(script[i:j].strip())
            i = j
        elif c in 'btTqQlL':
            while i < n and script[i] not in ';\n}':
                i += 1
    return out


def _small(path, cwd=None):
    """Text of a readable regular file (1 B – 256 KB) that is not key-like, else ''. Only searched, never shown."""
    import os
    import re
    p = _resolved(path, cwd)
    if not p or re.search(r'(?i)/(?:\.env[^/]*|[^/]*\.(?:pem|key)|id_[^/]*|[^/]*(?:credential|secret|token)[^/]*)$', p):
        return ''
    try:
        if os.path.isfile(p) and 0 < os.path.getsize(p) <= 262144:
            with open(p, 'rb') as f:
                return f.read(262144).decode('utf-8', 'replace')
    except OSError:
        pass
    return ''


def _patch_paths(body):
    """Every strip level of the `---` / `+++` file names of a unified / git patch."""
    import re
    out = []
    for p in re.findall(r'(?m)^(?:\+\+\+|---) ([^\t\n]+)', body):
        parts = p.strip().split('/')
        out += ['/'.join(parts[k:]) for k in range(len(parts)) if p != '/dev/null']
    return out


def _more_targets(c, d, prev, docs, command):
    import os
    import re
    from . import danger
    n, a = c.name, list(c.args)
    pos = danger._positionals(a)
    text = '\n'.join(a + [b for _, b, _ in docs] + (list(prev.words) if prev is not None and command.piped else []))
    if n == 'sed':
        scripts = _opt(a, None, '-e', '--expression') + [x[2:] for x in a if re.fullmatch(r'-e.+', x)]
        scripts += [a[i + 1] for i, x in enumerate(a[:-1]) if re.fullmatch(r'-[nrEsuzi]+e', x)]
        scripts += [_small(f, d) for f in _opt(a, None, '-f', '--file')]
        return [w for s in (scripts or pos[:1]) for w in _sed_w(s)]
    if n in ('ed', 'red', 'ex', 'vim', 'vi', 'nvim', 'view', 'gvim', 'vimdiff'):
        vals = _opt(a, None, '-c', '--cmd', '-S', '-u', '-i', '-T', '-w', '-W') if n not in ('ed', 'red') else _opt(a, None, '-p')
        files = [x for x in danger._positionals(a, {'-c', '--cmd', '-S', '-u', '-i', '-T', '-w', '-W', '-p'})
                 if not x.startswith('+') and x not in vals]
        return files + re.findall(_W_LINE, text.replace('\\n', '\n') + '\n' + '\n'.join(x[1:] for x in a if x[:1] == '+'))
    if n == 'dd':
        return [x[3:] for x in a if x.startswith('of=')]
    if n == 'sponge':
        return pos
    if n in ('curl', 'wget'):
        urls = [x for x in pos if '://' in x]
        name = [os.path.basename(u.split('?')[0].split('#')[0].rstrip('/')) or 'index.html' for u in urls]
        if n == 'curl':
            out = _opt(a, 'o', '--output') + _opt(a, 'D', '--dump-header') + _opt(a, 'c', '--cookie-jar')
            out += _opt(a, None, '--trace', '--trace-ascii', '--stderr', '--etag-save', '--libcurl', '--hsts', '--alt-svc')
            base = (_opt(a, None, '--output-dir') or [d or '.'])[0]
            if any(x in ('--remote-name', '--remote-name-all') or re.fullmatch(r'-[A-Za-z]*O[A-Za-z]*', x) for x in a):
                out += name
            return [os.path.join(base, x) for x in out]
        base = (_opt(a, 'P', '--directory-prefix') or [d or '.'])[0]
        out = _opt(a, 'O', '--output-document') + _opt(a, 'o', '--output-file') + _opt(a, 'a', '--append-output')
        return out + ([os.path.join(base, x) for x in name] if not _opt(a, 'O', '--output-document') else [])
    if n == 'rsync':
        dest = pos[-1] if len(pos) > 1 and not re.match(r'[^/]*:', pos[-1]) else None
        isdir = dest and os.path.isdir(_resolved(dest, d) or '')
        return ([(0, dest) if isdir else dest] + [os.path.join(dest, os.path.basename(x.rstrip('/'))) for x in pos[:-1]]
                if dest else []) + _opt(a, None, '--log-file', '--backup-dir')
    if n in ('tar', 'bsdtar', 'gtar'):
        flags = (a[0] if a and a[0][:1] != '-' else '') + ''.join(x[1:] for x in a if re.fullmatch(r'-[A-Za-z]+', x))
        out = []
        # Only a standalone stdout option after an unambiguous archive operand.
        # Redirections and subsequent commands are still handled by write_targets.
        stdout_member = (len(a) == 6 and a[0] == '-C' and a[2] in ('-xf', '-xzf', '-xjf', '-xJf')
                         and a[4] == '--to-stdout' and all(x and not x.startswith('-') for x in (a[1], a[3], a[5])))
        if not stdout_member and ('x' in flags or {'--extract', '--get'} & set(a)):
            out += [(0, x) for x in _opt(a, 'C', '--directory') or [d or '.']]
        if any(f in flags for f in 'cruA') or {'--create', '--append', '--update'} & set(a):
            out += _opt(a, None, '-f', '--file') + ([a[1]] if a and 'f' in a[0] and a[0][:1] != '-' and len(a) > 1 else [])
        return out
    if n == 'sqlite3':
        words = danger._positionals(a, {'-cmd', '-init', '-separator', '-newline', '-nullvalue', '-vfs', '-escape'})
        sql = words[1:] + _opt(a, None, '-cmd') + [_small(f, d) for f in _opt(a, None, '-init')]
        sql += [b for _, b, _ in docs] + [_small(f, d) for f in c.ins]
        out = [x for q in sql for x in re.findall(r'(?i)\.(?:backup|save|output|once|clone)\s+(?:main\s+)?([^\s;]+)|'
                                                    r'attach\s+(?:database\s+)?[\'"]([^\'"]+)', q) for x in x if x]
        ro = '-readonly' in a or re.search(r'mode=ro|immutable=1', words[0] if words else '') or (
            words[1:] and not c.ins and not docs and all(re.fullmatch('(?i)' + _SQL_READ, q) for q in words[1:]))
        return out + (words[:1] if not ro else [])
    if n == 'patch':
        base = (_opt(a, 'd', '--directory') or [d or '.'])[0]
        files = danger._positionals(a, {'-d', '--directory', '-i', '--input', '-o', '--output', '-p', '-B', '-r', '-D', '-z', '-F', '-V', '-Y'})
        body = ''.join(_small(f, d) for f in _opt(a, 'i', '--input') + files[1:2] + list(c.ins))
        return files[:1] + _opt(a, 'o', '--output') + [os.path.join(base, p) for p in _patch_paths(body)]
    if n in ('awk', 'gawk'):
        if not (re.search(r'(?:^|\s)(?:-i\s*|--include[=\s])inplace\b', ' '.join(a)) or 'inplace' in a):
            prog = pos[:1] if not _opt(a, None, '-f', '--file') else []
            return [m for p in prog for m in re.findall(r'>>?\s*"([^"]+)"', p)]
        return danger._positionals(a, {'-f', '--file', '-v', '-F', '-i', '--include', '-E'})[1:]
    if n == 'git':
        k, base, sub, here = 0, d, None, ''
        while k < len(a) and sub is None:
            if a[k] in ('-C', '--work-tree', '-c', '--git-dir', '--namespace'):
                if a[k] in ('-C', '--work-tree') and k + 1 < len(a):
                    base = here = _resolved(a[k + 1], base) or base
                k += 2
            elif a[k].startswith('--work-tree='):
                base = here = _resolved(a[k][12:], base) or base
                k += 1
            elif a[k][:1] == '-':
                k += 1
            else:
                sub = a[k]
        rest = a[k + 1:]
        if sub not in ('apply', 'am') or ({'--check', '--stat', '--numstat', '--summary'} & set(rest) and '--apply' not in rest):
            return []
        top, x = base or '.', base or '.'
        while x and x != '/':
            if os.path.exists(os.path.join(x, '.git')):
                top = x
                break
            x = os.path.dirname(x)
        sub_dir = (_opt(rest, None, '--directory') or [''])[0]
        body = ''.join(_small(f, base) for f in danger._positionals(rest, {'-p', '-C', '--exclude', '--include', '--directory'}) + list(c.ins))
        return [os.path.join(b, sub_dir, p) for b in {base or '.', top} for p in _patch_paths(body)] + \
            [(0, os.path.join(b, sub_dir)) for b in {base or '.', top} if sub_dir] + [(0, here)] * bool(here)
    if n == 'find':
        roots = []
        for x in a:
            if x[:1] in ('-', '(', '!'):
                break
            roots.append(x)
        execs = [a[i + 1] for i, x in enumerate(a[:-1]) if x in ('-exec', '-execdir', '-ok', '-okdir')]
        write = '-delete' in a or any(danger._base(x) not in _READ_ONLY for x in execs)
        return [(0, x) for x in roots or ['.']] * write + _opt(a, None, '-fprint', '-fprint0', '-fprintf', '-fls')
    if command.words and danger._base(command.words[0]) in ('xargs', 'parallel') and command.piped and prev is not None \
            and n not in _READ_ONLY and prev.words and danger._base(prev.words[0]) in ('echo', 'printf', 'find'):
        if danger._base(prev.words[0]) == 'find':
            return [(0, x) for x in prev.words[1:2] if x[:1] not in ('-', '(', '!')] or [(0, d or '.')]
        return [w for x in prev.words[1:] if x[:1] != '-' for w in x.replace('\\n', '\n').split()]
    return []
