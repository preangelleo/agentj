"""Process-local authority for a background completion."""
import os

from . import preference_values, provenance

TTL = 86400
KEY = 'agent.background_continuation'
TASK_READS = (('ps', '-p', 'PID'), ('systemctl', '--user', 'is-active', 'UNIT'))
TASK_PROGRAMS = frozenset({'ps', 'systemctl', 'journalctl', 'kill', 'pkill', 'killall'})


def enabled(agent):
    roster, host = agent.__dict__.get('claude_children'), getattr(agent, 'host', None)
    return (host is not None and not (roster is not None and roster.fused)
            and preference_values.get(getattr(host, 'preferences', {}), KEY, True) is True)


def invalidate(agent):
    """Owner or safety withdrawal: also withdraws owner orders already waiting in a queue."""
    agent._dispatch_epoch = object()
    other_input(agent)


def other_input(agent):
    """Input the owner did not send ends this session's continuation and any queue proof. An order
    the owner already gave keeps its pins (vr-dispatch-after-ticket-1220)."""
    agent._queue_epoch = object()
    host = getattr(agent, 'host', None)
    if host is not None and getattr(host, 'agent', None) is agent:
        from . import queued_transport
        queued_transport.discard(host)
    end_continuation(agent)


def end_continuation(agent):
    """Only an independently received status can leave the claimed queue epoch intact."""
    agent._continuation_epoch = object()
    agent.__dict__.pop('_continuation_chains', None)
    agent.__dict__.pop('_continuation_opening', None)


def input_message(send):
    # Host-injected system notices are not input from an outside author.
    return (send is not None and (getattr(send, 'hook_notice', None) or getattr(send, 'verified_mail_notice', False)
            or not getattr(send, 'background_done_ids', None)
            and provenance.normalize(getattr(send, 'source', None))['kind'] != 'system'))


class Grant:
    external_read = True

    def __init__(self, agent, roots, hop=0):
        self.agent, self.roots, self.hop = agent, roots, hop
        self.epoch = agent.__dict__.get('_continuation_epoch')

    def live(self):
        return (self.epoch is self.agent.__dict__.get('_continuation_epoch')
                and enabled(self.agent) and all(root.live() for root in self.roots))


def merge(agent, grants, *, hop, exact=False):
    if any(g is None or not g.live() for g in grants):
        return None
    depth = max(g.hop + hop for g in grants)
    roots = tuple({id(root): root for g in grants for root in g.roots}.values())
    return Grant(agent, roots, depth) if exact or depth <= 3 else None


def accepted(agent, send, *, starting=False):
    host = getattr(agent, 'host', None)
    if host is None or getattr(host, 'agent', None) is not agent or not input_message(send):
        return
    roster = agent.__dict__.get('claude_children')
    if roster is not None and roster.live() and not starting:
        roster.accept(send)
        return
    if not provenance.owner_intent(getattr(send, 'source', None), send):
        other_input(agent)


def _session(agent):
    session = getattr(agent, 'session', None)
    if isinstance(session, dict):
        return session.get('sessionId'), session.get('pid'), session.get('startedAt')
    return agent.host.st.agent_session(agent.kind), getattr(agent, 'proc', None)


class HostLaunch:
    def __init__(self, agent):
        self.agent, self.initial, self.identity = agent, _session(agent), None

    def bind(self):
        identity = _session(self.agent)
        if self.identity is None and all(identity[:2]) and all(
                a is None or a == b for a, b in zip(self.initial, identity)):
            self.identity = identity

    def live(self):
        agent, host = self.agent, self.agent.host
        return (self.identity is not None and host.agent is agent and self.identity == _session(agent)
                and not agent.halting and not host.stopped() and not host.stopping.is_set()
                and getattr(getattr(agent, 'proc', None), 'returncode', None) is None)


class Tasks:
    """R-0080: one completion notice's own jobs (one owner chain, all host-known), bound to the turn that reads them."""

    def __init__(self, host, send):
        self.host, self.send, self.rows = host, send, send.tasks
        self.gen = self._gen()

    def _gen(self):
        host = self.host
        agent = host.agent
        return (agent, agent.kind, _session(agent)[0], str(host.hist.epoch), agent.__dict__.get('_continuation_epoch'),
                tuple(sorted((d, host.st.sign_key(d)) for d in host.st.devices())))     # any pairing change ends it

    def live(self):
        host, launch = self.host, self.host.busy.launch
        return (getattr(host.agent, 'cur_send', None) is self.send and self.send.state not in ('cancelled', 'failed')
                and self._gen() == self.gen and not host.stopped() and not host.stopping.is_set()
                and all(launch.chain(row[1]) and launch.task(row[0]) == row[1:] for row in self.rows))


def _alive_as(pid, start):
    try:
        with open('/proc/%d/stat' % pid) as f:
            return f.read().rsplit(')', 1)[1].split()[19] == start
    except (OSError, IndexError):
        return None


def task_read(tasks, name, args):
    if not isinstance(tasks, Tasks) or not tasks.live():
        return False
    pids = {str(r[2]): r[3] for r in tasks.rows if type(r[2]) is int and r[2] > 1}
    units = {r[4] for r in tasks.rows if r[4] and not r[4].startswith('-')}
    for shape in TASK_READS:
        if (shape[0], len(shape) - 1) != (name, len(args)):
            continue
        if all(got in pids and _alive_as(int(got), pids[got]) is not False if want == 'PID' else got in units
               if want == 'UNIT' else got == want for want, got in zip(shape[1:], args)):
            return True
    return False


def _record(agent, cid, grant):
    from .claude_children import KEEP, Roster
    book = agent.__dict__.setdefault('_continuation_chains', {})
    pending = getattr(agent.host, 'dispatch_registrations', None)
    if pending and cid not in book and len(book) >= KEEP:
        protected = pending.queued_chains()
        # At most LIMIT tickets + LIMIT runs, below the regular roster bound.
        book.pop(next(key for key in book if key not in protected))
    Roster._put(book, cid, grant)


def remember(agent, send, cid):
    if getattr(getattr(agent, 'host', None), 'agent', None) is not agent:
        return
    from .claude_children import Launch
    anchor = HostLaunch(agent)
    proof = Launch.capture(anchor, send, TTL)
    if proof:
        grant = Grant(agent, (proof,))
        grant.original = (send.source, send.approval_origin, agent.host._approval_origins[send.turn])
        _record(agent, cid, grant)
        agent._continuation_opening = anchor


def seal(agent):
    opening = agent.__dict__.pop('_continuation_opening', None)
    if opening is not None:
        opening.bind()


def _host_chain(agent):
    from .background_done import chain_turn
    ids = (chain_turn(agent) or {}).get('ids')
    if not isinstance(ids, list) or not 0 < len(ids) <= 3 or not all(isinstance(cid, str) for cid in ids):
        return None
    return ids


def begin(host, send):
    agent = getattr(host, 'agent', None)
    if agent is None or getattr(agent, 'cur_send', None) is not send or getattr(agent, 'host', None) is not host:
        return
    from .background_done import CompletionSend
    if type(send) is not CompletionSend or hasattr(send, 'continuation'):
        return
    send.job_reads = Tasks(host, send) if getattr(send, 'tasks', ()) else None
    ids = _host_chain(agent)
    book = agent.__dict__.get('_continuation_chains', {})
    exact = send is getattr(getattr(host, 'background_done', None), 'inflight', None)
    send.continuation_checked = exact
    lookup = book.get if exact else book.pop
    send.continuation = merge(agent, [lookup(cid, None) for cid in dict.fromkeys(ids)], hop=1, exact=exact) if ids else None
    if send.continuation is not None:
        host.st.log('host_continuation', id=send.turn, hop=send.continuation.hop, result='open')
        link(host)


def link(host):
    """Attach a new launch window to the same original authority once the adapter proves delivery."""
    grant = current(host)
    if grant is None:
        return
    send = host.agent.cur_send
    if send is not getattr(host.background_done, 'inflight', None) or getattr(send, 'continuation_linked', False):
        return
    launch = host.busy.launch
    chain = send.owner_chain
    if cid := launch.follow(chain['at'], chain['words']):
        _record(host.agent, cid, grant)
        send.continuation_linked = True


def choose():
    from .ask import note
    return {'behavior': 'deny', 'reason': 'autonomous',
            'message': note('autonomous', 'zh') + ' / ' + note('autonomous', 'en')}


def current(host):
    from . import host_turns
    if not host_turns.is_host_completion(host):
        return None
    agent, send = host.agent, host.agent.cur_send
    grant = getattr(send, 'continuation', None)
    if not isinstance(grant, Grant):
        return None
    if not grant.live() or not _host_chain(agent):
        return None
    if agent.kind == 'claude' and isinstance(getattr(agent, 'session', None), dict):
        from .shared_turn_origin import TranscriptAttestation
        att = agent.native_request
        if not (isinstance(att, TranscriptAttestation) and att.send is send and att.consumed
                and agent.phone_turn and not agent.phone_claim):
            return None
    roster = agent.__dict__.get('claude_children')
    if roster is not None and (not roster.live() or roster.send is not send
                               or roster.brackets and (roster.turn != 'host' or roster.opener is not send)):
        return None
    return grant


def shared_current(host):
    """Only the main-thread request tied to the attested native completion prompt."""
    from . import host_turns
    agent = getattr(host, 'agent', None)
    if agent is None or not host_turns.is_native_completion(host) or getattr(agent, 'phone_turn', False):
        return None
    binding = agent.__dict__.get('_native_followup')
    if (not binding or agent.__dict__.get('_owner_cancel_overflow')
            or provenance.unattended_turn(agent) != 'system'
            or provenance._shared_child(agent) is not provenance._UNSET):
        return None
    grant, session, prompt, generation, tasks = binding
    if ((session, prompt, generation) != ((agent.session or {}).get('sessionId'), agent.turn_prompt_id, agent.turn_gen)
            or not grant.live()):
        return None
    board = host.busy
    if all(key not in agent.__dict__.get('_owner_cancelled_tasks', ()) and board.launched.get(key) is False
           and board.native_starts.get(key, {}).get('generation') == ident for key, ident in tasks):
        return grant


def permission_grant(host):
    from . import claude_children
    native = claude_children.request(host)
    if native is not None:
        return native.launch if isinstance(native.launch, Grant) and native.live() else None
    return current(host) or shared_current(host)


async def agent_question(agent, card, gone):
    host = agent.host
    task = getattr(host, 'task_label', None)
    from . import harness_dialog
    if harness_dialog.owner(agent):
        if not harness_dialog.safe_card(card):
            harness_dialog.fallback(agent, harness_dialog.display(card))
            return 'cancel', None
        return await host.question(card, gone, task=task, native_menu=True)
    if getattr(host, 'agent', None) is agent and permission_grant(host):
        return await host.question(card, gone, task=task, agent_choice=True)
    return await host.question(card, gone, task=task)


def cli_question(host, pid, uid):
    """A shell question can return control to the Agent, without granting the caller any operation."""
    from . import busy_launch, busy_native
    if uid != os.getuid() or type(pid) is not int or current(host) is None:
        return False
    return bool(busy_native.main_launch_chain(host, pid, busy_launch.procs()))

def decided(host, native, send, decision, act):
    if native is not None:
        roster = native.roster
        roster.counts[decision == 'deny'] += 1
        host.st.log('claude_continuation', id=roster.first, hop=native.launch.hop,
                    allow=roster.counts[0], deny=roster.counts[1], result='decision')
    else:
        host.st.log('host_continuation', id=getattr(send, 'turn', None), allow=int(decision == 'allow'), deny=int(decision == 'deny'))
    if decision == 'deny':
        held(host, native, send, *act)


_WHAT = {'card': ('需要审批卡的操作', 'an action that needs an approval card'),
         'fingerprint': ('花钱或不可逆的操作', 'a paid or irreversible action'),
         'outbound': ('把内容发到外部', 'sending data outside'),
         'credentials': ('碰凭据', 'touching credentials'),
         'opaque': ('跑一条看不出效果的命令', 'a command whose effect cannot be read'),
         'service': ('动系统服务', 'touching a system service'),
         'startup': ('改设置、定时任务或启动项', 'changing settings, schedules or startup files'),
         'scope': ('超出这项后台活范围的一步', 'a step outside this background job')}


def owner_work(native, send):
    """The running background follow-up is owner-launched work (whatever its grant's state)."""
    if native is not None:
        return len(native.notice or ()) == 3
    return getattr(send, 'owner_launched', False) or isinstance(getattr(send, 'owner_chain', None), dict)


def _shown(tool, inp):
    """Program names and destination hosts only — never arguments, values or URL paths (security r1 M1)."""
    import re
    from . import approval_offlist, danger
    text = approval_offlist._command(inp)
    if not text:
        return '%s %s' % (tool, os.path.basename(str(inp.get('file_path') or inp.get('path') or ''))), ''
    try:
        names = [x.name for cmd in danger.lex(text) for x in danger.unwrap(cmd)]
    except Exception:  # noqa: BLE001 — unreadable: name nothing
        names = []
    names = [os.path.basename(n) for n in dict.fromkeys(names) if isinstance(n, str) and re.fullmatch(r'[\w.+-]{1,40}', n)][:4]
    hosts = [h for h in re.findall(r'[a-z][a-z0-9+.-]*://([^\s\'"<>]*)', text, re.I)]
    hosts = dict.fromkeys(h if re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]{0,252}(?::\d{1,5})?', h) else '…'
                          for h in (re.split(r'[/?#]', h, 1)[0] if '@' not in h else '…' for h in hosts))
    return ' '.join(names) or tool, ' '.join(hosts)


def held(host, native, send, tool, inp, why=None):
    """董事长 12-06: an owner-launched background follow-up stopped at a step only the owner can allow → one bubble
    naming that step, with one reply button. No card from this turn (ADR-0307); the step runs again in the owner's
    turn. Credential / private-state steps stay refused in the owner's turn too → nothing to tap, nothing posted."""
    told = native.roster if native is not None else send
    if told is None:
        return
    if (why in ('credential', 'private_state') or getattr(told, 'told', False)
            or getattr(send, 'continuation_checked', False) and why not in _WHAT):
        return
    try:
        shown, hosts = _shown(tool, inp if isinstance(inp, dict) else {})
        zh, en = _WHAT.get(why, ('新的改动', 'a new change'))
        dead = why not in _WHAT
        if host.lang == 'en':
            text = ('%sThe next step after the background job is %s (`%s`). ' % (
                'The background follow-up\'s permission has ended (another author wrote in, 24 hours passed or 3 hand-offs '
                'were used). ' if dead else '', en, shown + (' → ' + hosts if hosts else ''))
                + ('Tap “Go ahead” and I will send it in your turn; such sends get no card there.' if why == 'outbound' else
                   'It needs your OK: tap “Go ahead” and I will redo it in your turn, with the usual card where one applies.')
                + '\n\n[Go ahead](reply:Go ahead)')
        else:
            text = ('%s后台活结束后，接着要做的这一步是%s（`%s`）。' % (
                '后台续做的授权已失效（中间来过别人的消息、超过 24 小时或已接力 3 次）。' if dead else '', zh,
                shown + (' → ' + hosts if hosts else ''))
                + ('要发就点「接着做」，我在您的回合里直接发，不再弹卡。' if why == 'outbound' else
                   '这一步要您点头：点「接着做」，我在您的回合里重做，要审批的照常弹审批卡。')
                + '\n\n[接着做](reply:接着做)')
        host.hist_add({'k': 'agent', 'text': '', **({'quote': {'id': send.turn}} if send is not None else {})}, text, 'done')
        told.told = True
    except Exception:  # noqa: BLE001 — a bubble never breaks the refusal it follows
        host.st.log('host_continuation', result='held_bubble_failed')


def fused(host):
    zh = '后台续做来源核对不符，本次运行的自动续做已关闭。'
    en = 'The background continuation could not be verified. Automatic continuation is off until the session restarts.'
    host.hist_add({'k': 'agent', 'text': ''}, en if host.lang == 'en' else zh, 'done')


def restricted(host, tool, inp, cwd, grant, tasks=None):
    """→ why the step is held for the owner (a _WHAT key, truthy), or False."""
    from . import approval_offlist, danger, policy_registry, trust_taint, uv_list

    env = uv_list.host_environment(host)
    if (tool in approval_offlist.NATIVE_CARDS or tool in approval_offlist.CARD_LIST or tool in policy_registry.HOST_TOOLS
            or uv_list.required(tool, inp, cwd=cwd, env=env)):
        return 'card'
    if uv_list.fingerprint_command(tool, inp, cwd=cwd, env=env, host=host):
        return 'fingerprint'
    if grant.external_read and trust_taint.outbound(tool, inp):
        return 'outbound'
    op = approval_offlist._operation(tool)
    native = 'Bash' if op in approval_offlist._SHELL_TOOLS else tool
    data = {'command': approval_offlist._command(inp)} if native == 'Bash' else inp
    cats = danger.classify(native, data, env=env).cats
    for cat in ('credentials', 'opaque', 'service'):
        if cat in cats:
            return cat
    if 'delete' in cats:
        return 'fingerprint'
    if native == 'Bash':
        for cmd in danger.lex(data['command']):
            for simple in danger.unwrap(cmd):
                args, argv = uv_list._agentj_args(simple.name, simple.args), list(simple.args)
                if simple.name in TASK_PROGRAMS:
                    if not (task_read(tasks, simple.name, argv)
                            or simple.name == 'systemctl' and approval_offlist._systemctl_ok(argv)
                            or simple.name == 'journalctl' and approval_offlist._journal_ok(argv)):
                        return 'scope'
                    continue
                if (args and args[:2] == ['config', 'set']
                        or simple.name == 'crontab' and list(simple.args) != ['-l']
                        or simple.name == 'systemd-run' and '--user' in simple.args
                        or simple.name == 'systemctl' and '--user' in simple.args
                        and not approval_offlist._systemctl_ok(list(simple.args))):
                    return 'startup'
    home = env.get('HOME') or os.path.expanduser('~')
    config = env.get('XDG_CONFIG_HOME') or home + '/.config'
    startup = {home + '/' + name for name in (
        '.profile', '.bashrc', '.bash_profile', '.bash_login', '.bash_logout', '.zshenv', '.zprofile',
        '.zshrc', '.zlogin', '.zlogout', '.kshrc', '.cshrc', '.tcshrc', '.login', '.logout')}
    trees = (config + '/fish', config + '/systemd/user', home + '/.local/share/systemd/user',
             home + '/.config/systemd/user', '/etc/systemd/user', '/usr/lib/systemd/user', '/var/spool/cron')
    import tempfile
    roots = [os.path.realpath(d) for d in (cwd, tempfile.gettempdir()) if d and os.path.realpath(d) != '/']
    for target in uv_list.write_targets(tool if op in ('exec_command', 'shell_command', 'execute_command') else native,
                                        data | {k: inp[k] for k in ('workdir',) if k in inp}, cwd=cwd, lexical=True):
        if target and (target in startup or target in ('/etc/crontab', '/etc/anacrontab')
                       or any(target == d or target.startswith(d + '/') for d in trees)
                       or '/.git/hooks/' in target + '/' or target.startswith('/etc/cron.')):
            return 'startup'
        if target and not all(any(t == r or t.startswith(r + '/') for r in roots) for t in (target, os.path.realpath(target))):
            return 'scope'
    return False
