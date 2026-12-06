"""Process-local authority for a background completion."""
import os

from . import preference_values, provenance

TTL = 86400
KEY = 'agent.background_continuation'


def enabled(agent):
    roster, host = agent.__dict__.get('claude_children'), getattr(agent, 'host', None)
    return (host is not None and not (roster is not None and roster.fused)
            and preference_values.get(getattr(host, 'preferences', {}), KEY, True) is True)


def invalidate(agent):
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


def merge(agent, grants, *, hop):
    if any(g is None or not g.live() for g in grants):
        return None
    depth = max(g.hop + hop for g in grants)
    roots = tuple({id(root): root for g in grants for root in g.roots}.values())
    return Grant(agent, roots, depth) if depth <= 3 else None


def accepted(agent, send, *, starting=False):
    host = getattr(agent, 'host', None)
    if host is None or getattr(host, 'agent', None) is not agent or not input_message(send):
        return
    roster = agent.__dict__.get('claude_children')
    if roster is not None and roster.live() and not starting:
        roster.accept(send)
        return
    owner = provenance.owner_intent(getattr(send, 'source', None), send)
    running = getattr(agent, 'cur_send', None)
    if starting or not (owner and provenance.owner_intent(getattr(running, 'source', None), running)):
        had = agent.__dict__.get('_continuation_chains') or getattr(running, 'continuation', None)
        invalidate(agent)
        if had and owner:
            remind(host, send)


def _session(agent):
    session = getattr(agent, 'session', None)
    if isinstance(session, dict):
        return session.get('sessionId'), session.get('pid'), session.get('startedAt')
    return agent.host.st.agent_session(agent.kind), getattr(agent, 'proc', None)


class HostLaunch:
    def __init__(self, agent):
        self.agent, self.initial, self.identity = agent, _session(agent), None

    def live(self):
        agent, host = self.agent, self.agent.host
        return (self.identity is not None and host.agent is agent and self.identity == _session(agent)
                and not agent.halting and not host.stopped() and not host.stopping.is_set()
                and getattr(getattr(agent, 'proc', None), 'returncode', None) is None)


def remember(agent, send, cid):
    if getattr(getattr(agent, 'host', None), 'agent', None) is not agent:
        return
    from .claude_children import Launch, Roster
    anchor = HostLaunch(agent)
    proof = Launch.capture(anchor, send, TTL)
    if proof:
        book = agent.__dict__.setdefault('_continuation_chains', {})
        Roster._put(book, cid, Grant(agent, (proof,)))
        agent._continuation_opening = anchor


def seal(agent):
    opening = agent.__dict__.pop('_continuation_opening', None)
    if opening is not None:
        identity = _session(agent)
        if all(identity[:2]) and all(a is None or a == b for a, b in zip(opening.initial, identity)):
            opening.identity = identity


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
    if type(send) is not CompletionSend:
        return
    ids = _host_chain(agent)
    book = agent.__dict__.get('_continuation_chains', {})
    send.continuation = merge(agent, [book.pop(cid, None) for cid in dict.fromkeys(ids)], hop=1) if ids else None
    if send.continuation is None:
        # Only owner-launched work has a next step to confirm; any other completion just reports, as before 0311.
        if getattr(send, 'owner_launched', False) or isinstance(getattr(send, 'owner_chain', None), dict):
            remind(host, send)
    else:
        host.st.log('host_continuation', id=send.turn, hop=send.continuation.hop, result='open')


def current(host):
    from . import host_turns
    if not host_turns.is_host_completion(host):
        return None
    agent, send = host.agent, host.agent.cur_send
    grant = getattr(send, 'continuation', None)
    if not isinstance(grant, Grant):
        return None
    if not grant.live() or not _host_chain(agent):
        remind_once(host, send)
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


def decided(host, native, send, decision):
    if native is not None:
        roster = native.roster
        roster.counts[decision == 'deny'] += 1
        host.st.log('claude_continuation', id=roster.first, hop=native.launch.hop,
                    allow=roster.counts[0], deny=roster.counts[1], result='decision')
        if decision == 'deny':
            roster.remind()
    else:
        if decision == 'deny':
            remind_once(host, send)
        host.st.log('host_continuation', id=send.turn, allow=int(decision == 'allow'), deny=int(decision == 'deny'))


def remind_once(host, send):
    if not getattr(send, '_continuation_told', False):
        send._continuation_told = True
        remind(host, send)


def remind(host, send=None, *, fused=False):
    if fused:
        zh = '后台续做来源核对不符，本次运行的自动续做已关闭。'
        en = 'The background continuation could not be verified. Automatic continuation is off until the session restarts.'
    else:
        zh = '后台任务已结束。请回复「继续」确认下一步。'
        en = 'The background task finished. Reply “continue” to confirm the next step.'
    src = {'k': 'agent', 'text': ''}
    if send is not None:
        src['quote'] = {'id': send.turn}
    host.hist_add(src, en if host.lang == 'en' else zh, 'done')


def restricted(host, tool, inp, cwd, grant):
    from . import approval_offlist, danger, policy_registry, trust_taint, uv_list

    env = uv_list.host_environment(host)
    if (tool in approval_offlist.NATIVE_CARDS or tool in approval_offlist.CARD_LIST or tool in policy_registry.HOST_TOOLS
            or uv_list.required(tool, inp, cwd=cwd, env=env)
            or uv_list.fingerprint_command(tool, inp, cwd=cwd, env=env, host=host)
            or grant.external_read and trust_taint.outbound(tool, inp)):
        return True
    op = approval_offlist._operation(tool)
    native = 'Bash' if op in approval_offlist._SHELL_TOOLS else tool
    data = {'command': approval_offlist._command(inp)} if native == 'Bash' else inp
    if set(danger.classify(native, data, env=env).cats) & {'opaque', 'credentials', 'service'}:
        return True
    if native == 'Bash':
        for cmd in danger.lex(data['command']):
            for simple in danger.unwrap(cmd):
                args = uv_list._agentj_args(simple.name, simple.args)
                if (args and args[:2] == ['config', 'set']
                        or simple.name == 'crontab' and list(simple.args) != ['-l']
                        or simple.name == 'systemd-run' and '--user' in simple.args
                        or simple.name == 'systemctl' and '--user' in simple.args
                        and not approval_offlist._systemctl_ok(list(simple.args))):
                    return True
    home = env.get('HOME') or os.path.expanduser('~')
    config = env.get('XDG_CONFIG_HOME') or home + '/.config'
    startup = {home + '/' + name for name in (
        '.profile', '.bashrc', '.bash_profile', '.bash_login', '.bash_logout', '.zshenv', '.zprofile',
        '.zshrc', '.zlogin', '.zlogout', '.kshrc', '.cshrc', '.tcshrc', '.login', '.logout')}
    trees = (config + '/fish', config + '/systemd/user', home + '/.local/share/systemd/user',
             home + '/.config/systemd/user', '/etc/systemd/user', '/usr/lib/systemd/user', '/var/spool/cron')
    for target in uv_list.write_targets(tool if op in ('exec_command', 'shell_command', 'execute_command') else native,
                                        data | {k: inp[k] for k in ('workdir',) if k in inp}, cwd=cwd, lexical=True):
        if target and (target in startup or target in ('/etc/crontab', '/etc/anacrontab')
                       or any(target == d or target.startswith(d + '/') for d in trees)
                       or '/.git/hooks/' in target + '/' or target.startswith('/etc/cron.')):
            return True
    return False
