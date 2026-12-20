"""Explicit-list approval adapter; existing wire signatures and UV verifier remain owners."""
import asyncio
import copy
from collections.abc import Callable
import json
import os
from dataclasses import dataclass
import secrets
import stat
import time
from . import approval_review, approvals, card_turn, policy_registry, uv_list

PARKED_RENEW_GRACE = 30  # time for the existing phone action before refreshing unattended


@dataclass(frozen=True)
class StateSubject:
    """One request's concrete controller State; no authority from tool fields."""
    state: object
    configured: str
    root: str
    device: int
    inode: int
    channel: str

    @classmethod
    def capture(cls, host):
        state = host.st
        configured = os.path.abspath(state.root)
        root = os.path.realpath(configured)
        info = os.stat(root)
        if not stat.S_ISDIR(info.st_mode):
            raise OSError('state root unavailable')
        return cls(state, configured, root, info.st_dev, info.st_ino, state.config()['channel'])

    def live(self, host):
        try:
            info = os.stat(self.root)
            return (host.st is self.state and host.channel == self.channel
                    and self.state.config().get('channel') == self.channel
                    and os.path.abspath(self.state.root) == self.configured
                    and os.path.realpath(self.configured) == self.root
                    and (info.st_dev, info.st_ino) == (self.device, self.inode))
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return False

    def record(self, host, **fields):
        """Retain approvals.record's schema, with append anchored to the captured inode.

        A root renamed between live() and open() must never redirect this audit to
        its replacement. No descriptor survives the synchronous append.
        """
        if not self.live(host):
            return None
        from types import SimpleNamespace
        try:
            fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError:
            return None
        try:
            info = os.fstat(fd)
            if (info.st_dev, info.st_ino) != (self.device, self.inode) or not self.live(host):
                return None
            def append(path, line):
                out = os.open('approvals.log', os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW,
                              0o600, dir_fd=fd)
                try:
                    os.write(out, (line + '\n').encode())
                finally:
                    os.close(out)
            audit = SimpleNamespace(config=lambda: {'channel': self.channel},
                                    approvals_path='approvals.log', append_private=append)
            return approvals.record(audit, **fields)
        except OSError:
            return None
        finally:
            os.close(fd)


def state_live(host, ask):
    subject = getattr(ask, 'state_subject', None)
    return subject is None or (type(subject) is StateSubject and subject.live(host))


def waiter_unavailable(ask):
    gone = getattr(ask, 'request_gone', None)
    return (gone is not None and gone.done()) or time.monotonic() >= ask.deadline


def unavailable_receipt(host, ask):
    frame = getattr(ask, 'unavailable_receipt', None)
    parked_renewal = getattr(ask, 'parked_renewal', None)
    if (frame and (parked_renewal[1]() if parked_renewal else getattr(ask, 'offer_renewal', False))
            and approval_review.renewal_live(host, ask)
            and not getattr(ask, 'review_renew_event', None)):
        return {**frame, 'renewable': True}
    return frame


def state_changed(host, ask):
    """Retire the pending card without touching a replacement State's files."""
    host.asks.pop(ask.rid, None)
    ask.withdrawn = 'state_authority_changed'
    if not ask.fut.done():
        ask.fut.set_result(('deny', None, None, None))
    return {'behavior':'deny', 'reason':'state_authority_changed',
            'message':'Controller state changed; approval cancelled, no operation confirmed.'}


@dataclass(frozen=True)
class SettingsContext:
    """Host-held AuthRescue settings subject, never a field accepted from a tool."""
    host: object
    owner: object
    session: object
    input_sha: str
    nonce: str
    until: float
    binding: object
    page: tuple = ('AI 账户登录', 'AI account login')
    @classmethod
    def capture(cls, host, owner, session, inp):
        if owner is not getattr(host, 'auth_rescue', None) or not host._paired_live(session):
            raise ValueError('settings session changed')
        item = cls(host, owner, session, approvals.input_digest(inp), secrets.token_hex(16), time.monotonic() + host.ask_ttl, None)
        object.__setattr__(item, 'binding', item.current(host))
        book = host.__dict__.setdefault('_auth_settings_requests', {})
        for key, old in list(book.items()):
            if time.monotonic() >= old.until:
                book.pop(key, None)
        if len(book) >= 64:
            raise ValueError('settings requests full')
        book[item.nonce] = item
        return item

    def current(self, host):
        session = self.session
        if (host is not self.host or getattr(host, 'auth_rescue', None) is not self.owner
                or not host._paired_live(session) or host.stopped()
                or host.stopping.is_set()):
            return None
        pk = host.st.passkey_of_device(session.device)
        public = {key: pk.get(key) for key in ('id', 'alg', 'spki', 'rp')} if pk else None
        return (host.st, host.channel, str(host.hist.epoch), host.kp.pub, session.cid, session.device, session.pub,
                host.st.sign_key(session.device), approval_review.digest(public))

    def live(self, host):
        return (time.monotonic() < self.until and self.binding is not None
                and self.current(host) == self.binding
                and host.__dict__.get('_auth_settings_requests', {}).get(self.nonce) is self)

    def discard(self):
        self.host.__dict__.get('_auth_settings_requests', {}).pop(self.nonce, None)

    def origin(self, summary):
        return {'session': self.binding[2], 'message_id': None, 'root_message_id': None,
                'channel': 'phone', 'sender': '', 'text': summary, 'verified': True,
                'suspicious': False, 'initiator': '遥控器设置 / Remote settings', 'chain': []}


@dataclass(frozen=True)
class NativeContext:
    """In-process capability; never deserialized from a tool input or wire field."""
    adapter: object
    process: object
    cwd: str
    session: str

    @classmethod
    def capture(cls, adapter):
        return cls(adapter, getattr(adapter, 'proc', None), os.path.realpath(adapter.cfg['dir']),
                   str(getattr(adapter, 'tid', None) if adapter.kind == 'codex' else getattr(adapter, 'sid', None)))

    def live(self, host):
        a = self.adapter
        return (getattr(a, 'host', None) is host and getattr(a, 'proc', None) is self.process
                and os.path.realpath(a.cfg['dir']) == self.cwd
                and str(getattr(a, 'tid', None) if a.kind == 'codex' else getattr(a, 'sid', None)) == self.session)


@dataclass(frozen=True)
class PermissionContext:
    """A claimed local permission connection with a launch-time cwd, not wire cwd."""
    host: object
    writer: object
    cwd: str
    process: object = None
    wait_id: int | None = None
    root_wait: Callable[[], bool] | None = None
    tool_use_id: str | None = None

    @property
    def session(self):
        return 'permission-connection:' + str(id(self.writer))

    def live(self, host):
        return host is self.host and host.perm_w is self.writer


def _seam_cwd(host, cwd):
    from . import trust_taint
    return trust_taint.effective_cwd(host, cwd)


def _retry_display_matches(tool, cwd, inp, summary):
    heading = f'{tool}\nWorking directory: '
    shown_cwd, _, body = summary[len(heading):].partition('\n')
    if shown_cwd == '~' or shown_cwd.startswith('~/'):
        shown_cwd = os.path.expanduser(shown_cwd)
    return summary.startswith(heading) and shown_cwd == cwd and json.loads(body) == inp


async def ask(host, Ask, tool, inp, *, gone=None, ttl=None, grant_info=False,
              receipt=None, only=None, host_card=False, settings_session=None, bounded_context=None, harness_permission=False, task_actions=None, task_target=None, native_context=None, settings_context=None, front=None, background=None, order_owner=False, issued=None, origin=None):
    from . import claude_children, goal_steps, host_turns
    child_request = claude_children.request(host)
    step_agent = host.agent
    request_send = goal_steps.request_step(host, background=background, settings=settings_context, child=child_request)
    goal_step = getattr(request_send, "goal_step", None)
    try:
        state_subject = StateSubject.capture(host)
    except (OSError, ValueError, TypeError, KeyError):
        return {'behavior':'deny', 'reason':'state_authority_changed'}
    # JSON from a native transport must normalize before inventory/path checks,
    # settings-input hashes or display hashes. Never echo exception repr/values.
    try:
        if not isinstance(tool, str) or not isinstance(inp, dict):
            raise TypeError('shape')
        tool.encode('utf-8')
        input_json = approval_review.canonical(inp)
        input_json.encode('utf-8')
        for value in (task_actions, task_target):
            if value is not None:
                approval_review.canonical(value).encode('utf-8')
    except (ValueError, TypeError, RecursionError, OverflowError):
        if isinstance(receipt, dict):
            receipt.update(reason='invalid_input', approval_card_shown=False)
        host.st.log('ask_done', decision='deny', reason='invalid_input')
        return {'behavior':'deny', 'reason':'invalid_input',
                'message':'请求内容格式无效，未执行 / Invalid request data; no operation executed.'}
    if settings_context is not None and (type(settings_context) is not SettingsContext
            or tool != 'AuthRescue' or not host_card or settings_context.session is not settings_session
            or only != settings_session.device or settings_context.input_sha != approvals.input_digest(inp)
            or not settings_context.live(host)):
        return {'behavior': 'deny', 'reason': 'session_changed'}
    if native_context is not None and (not isinstance(native_context, (NativeContext, PermissionContext)) or not native_context.live(host)):
        return {'behavior':'deny', 'reason':'native_context_changed', 'message':'Native session context changed; no operation executed.'}
    from .failover import allowed_request
    if not allowed_request(host):
        return {'behavior': 'deny', 'reason': 'authority_changed', 'message': 'Continuation authority expired.'}
    cwd = native_context.cwd if native_context is not None else (getattr(host, 'agent_cfg', None) or {}).get('dir')
    from .claude_auto_retry import RetryContext
    retry = type(native_context) is RetryContext
    if retry and (not harness_permission or not await native_context.admits(host, tool, inp)):
        return {'behavior': 'deny', 'reason': 'native_context_changed'}
    def refused(reason, message):
        if goal_step:
            host.goals.steps.mark_approval(step_agent, request_send, denied=True)
        if not state_subject.live(host):
            return {'behavior':'deny', 'reason':'state_authority_changed',
                    'message':'Controller state changed; no operation confirmed.'}
        # No card was displayed. Keep the original request's metadata-only
        # audit linkage without collecting source text or inventing a signer.
        rid = secrets.token_hex(16)
        agent = getattr(host.agent, 'kind', '?')
        recorded = state_subject.record(host, rid=rid, agent=agent, tool=tool,
            input_sha256=approvals.input_digest(inp),
            shown_sha256=approvals.shown_digest(tool, '[not displayed]'),
            decision='deny', reason=reason, cats=[], task_id=host._task_id())
        if recorded is None or not state_subject.live(host):
            return {'behavior':'deny', 'reason':'state_authority_changed'}
        if isinstance(receipt, dict):
            receipt.update(id=rid, reason=reason, approval_card_shown=False)
        host.st.log('ask_done', id=rid, agent=agent, tool=tool, decision='deny', reason=reason)
        return {'behavior':'deny', 'message':message, 'reason':reason}
    if not state_subject.live(host):
        return refused('state_authority_changed', 'Controller state changed; no operation confirmed.')
    if host.stopping.is_set():
        return refused('serve_stop', 'Agent J serve has stopped; no operation executed.')
    if host.stopped():
        return refused('estop', '已急停，未执行 / Stop everything is on; no operation executed.')
    from . import approval_level, approval_offlist
    initial_grant = approval_level.active_grant(host) if settings_context is None else None

    def blocked_source():
        return settings_context is None and approval_level.external_request(host, background=background)

    if child_request is not None and not child_request.live():
        return refused('state_authority_changed', 'Native request expired.')
    if blocked_source():
        # Preserve the more specific credential and ingress refusals. No
        # positive classifier result can override the source rejection.
        if not harness_permission and tool in policy_registry.HOST_TOOLS:
            from . import application_ingress
            if application_ingress.ordinary(host, tool, inp).get('reason') == 'application_ingress_unverified':
                application_ingress.refused(host, tool)
                return refused('application_ingress_unverified', application_ingress.unverified_detail())
        src = approval_offlist.source(host, background=background)
        decision, reason, key = await asyncio.to_thread(approval_offlist.decide, host, tool, inp, cwd, src)
        if decision == 'deny':
            zh, en = approval_offlist._REFUSALS[key]
            from . import claude_children
            return refused(reason, zh.format(**src) + ' / ' + en.format(**src) + claude_children.merged_note(host))
        return refused('off_list_write_external',
                       '外部材料或未核实来源不能授权操作 / External or unverified input cannot authorize an action.')
    if harness_permission and background is None and settings_context is None:
        from . import approval_offlist, continuation
        grant = continuation.permission_grant(host)
        if isinstance(grant, continuation.Grant):
            def live_continuation():
                return (task_actions is None and (gone is None or not gone.done())
                        and (native_context is None or native_context.live(host))
                        and continuation.permission_grant(host) is grant)

            src = approval_offlist.source(host)
            if src['type'] != 'host_system' or not live_continuation():
                return {'behavior': 'deny', 'reason': 'authority_changed'}
            if tool == 'AskUserQuestion':
                host.st.log('ask_done', tool=tool, decision='deny', reason='autonomous', card=False)
                return continuation.choose()
            src['continuation'] = grant
            return await approval_offlist.answer(host, tool, inp, _seam_cwd(host, cwd), src=src, receipt=receipt,
                                                 state_subject=state_subject, request_live=live_continuation)
    triggers = []
    uv = retry or uv_list.required(tool, inp, cwd=cwd, env=uv_list.host_environment(host), trigger=triggers)
    fingerprint = headless_fingerprint = headless_src = None
    confirmed_outbound = False
    if (not uv and settings_context is None and task_actions is None
            and (harness_permission or tool not in policy_registry.HOST_TOOLS)):
        # Parsed argv + a few stat calls on the closed credential inventory, like charge_command / required() above.
        fingerprint = uv_list.fingerprint_command(tool, inp, cwd=cwd, env=uv_list.host_environment(host), host=host)
    if fingerprint:
        from . import approval_offlist
        typed = approval_offlist.source(host, settings_context=settings_context, background=background,
                                        order_owner=order_owner)
        if typed.get('type') in uv_list.FINGERPRINT_SOURCES and typed.get('trust') in ('owner', 'host'):
            decided = await asyncio.to_thread(approval_offlist.decide, host, tool, inp, cwd, typed)
            uv = decided[0] == 'allow'
            if uv:
                triggers.append(fingerprint)
        else:
            headless_fingerprint, headless_src = fingerprint, typed
    if (not uv and settings_context is None and task_actions is None and background is None
            and (native_context is None or type(native_context) is PermissionContext)
            and (harness_permission or tool not in policy_registry.HOST_TOOLS)):
        from . import approval_offlist, trust_taint
        child = child_request.child if child_request is not None else None
        retained = {"retained": "external"} if child is not None and child.external_read else {}
        if trust_taint.tainted(getattr(host, 'agent', None)) is not None or retained:
            typed = approval_offlist.source(host, settings_context=settings_context, background=background,
                                            order_owner=order_owner)
            taint_kind = await asyncio.to_thread(trust_taint.escalates, host, tool, inp, _seam_cwd(host, cwd), typed, **retained)
            if taint_kind:
                uv = confirmed_outbound = True
                host.st.log('trust_taint_uv', kind=taint_kind, source_type=typed.get('type'), trust=typed.get('trust'))
            elif headless_src is None:
                headless_src = typed      # one reading of the source for the seam and the off-list answer below
    if host.stopping.is_set():
        return refused('serve_stop', 'Agent J serve has stopped; no operation executed.')
    if host.stopped():
        return refused('estop', '已急停，未执行 / Stop everything is on; no operation executed.')
    if blocked_source() or (initial_grant and approval_level.active_grant(host) != initial_grant):
        return refused('authority_changed', 'Request authority changed; no operation executed.')
    completion = (harness_permission and background is None and settings_context is None and host_turns.is_completion(host))
    if completion or (child_request is not None and (child_request.notice is not None or child_request.launch is None)):
        from . import approval_offlist
        if uv or tool in approval_offlist.NATIVE_CARDS:
            if completion or child_request.notice is not None:
                from . import continuation
                if continuation.owner_work(child_request, send := getattr(host.agent, 'cur_send', None)):
                    continuation.held(host, child_request, send, tool, inp, 'card')
                return refused('off_list_write_host_read',
                               '后台任务通知只可查询结果，新操作请主人重新发起 / A background completion may read results only. Ask the owner for a new request.'
                               + claude_children.merged_note(host))
            return refused('off_list_write_unknown', '无法核实子任务来源 / The child task source could not be verified.'
                           + claude_children.merged_note(host))
    if uv_list.git_config_read(tool, inp):
        # Keep existing credential-file, private-state and source refusals.
        # Git value listings never take the headless fingerprint exemption.
        from . import approval_offlist
        src = approval_offlist.source(host, background=background, order_owner=order_owner)
        authority = host._approval_live_authority()
        decision, reason, key = await asyncio.to_thread(approval_offlist.decide, host, tool, inp, _seam_cwd(host, cwd), src)
        if decision != 'allow':
            zh, en = approval_offlist._REFUSALS[key]
            return refused(reason, zh.format(**src) + ' / ' + en.format(**src))
        if host.stopping.is_set() or host.stopped():
            return refused('estop', '已急停，未执行 / Stop everything is on; no operation executed.')
        if native_context is not None and not native_context.live(host):
            return refused('native_context_changed', 'Native session context changed; no operation executed.')
        # vr-full-allow-zero-card-1220d: a verified host turn / owner-created scheduled work under live signed Full
        # access reaches the audited zero-card allow below; every other source keeps this refusal.
        owner = src.get('trust') == 'owner' and src.get('type') in ('owner_remote', 'owner_terminal', 'owner_channel')
        system = src.get('type') in ('host_heartbeat', 'scheduled_task', 'host_system')
        if ((not owner and not (system and uv and approval_level.zero_card(
                    host, tool, background=background, settings_context=settings_context, only=only,
                    task_actions=task_actions, bounded_context=bounded_context)))
                or background is not None or child_request is not None
                or authority != host._approval_live_authority() or (gone is not None and gone.done())):
            return refused('git_config_read_source', uv_list.GIT_CONFIG_READ_UV)
    resume_context = approval_review.digest({'only':only,'host_card':bool(host_card),
        'harness_permission':bool(harness_permission),'task_actions':task_actions,'task_target':task_target,
        'cwd':os.path.realpath(cwd) if cwd else None,
        'native_session':native_context.session if native_context else None,
        'native_process':getattr(native_context.process,'pid',None) if native_context else None})
    from . import goal
    goal_card = tool == goal.TOOL and host_card and not harness_permission
    paid = tool == 'agentj data' and not harness_permission
    if paid and not host_card:
        return refused('application_ingress_unverified', 'No verified owner for this charge.')
    resumed = None if paid or goal_card or goal_step or retry or child_request is not None or completion else take_resume(host,tool,inp,uv,resume_context,settings_session)
    if resumed is not None:
        if isinstance(receipt,dict):
            receipt.update(reason='request_continuation',approval_card_shown=False)
        return {'behavior':'allow','updatedInput':inp,**({'grant_info':resumed} if grant_info else {})}
    from . import approval_offlist, approval_repeat
    repeat = (confirmed_outbound and child_request is None and not goal_step and not grant_info and gone is not None
              and type(native_context) is PermissionContext and native_context.tool_use_id
              and (native_context.tool_use_id, native_context.session, tool, approvals.input_digest(inp), _seam_cwd(host, cwd)))
    # Both hooks refer to the same native invocation. Never share a decision
    # between two commands with identical text, or issue a session grant.
    shared_call = None
    if (uv and harness_permission and native_context is not None
            and (tool == 'Bash' or uv_list.native_verification_required(tool, inp, cwd=cwd, env=uv_list.host_environment(host)))
            and child_request is None and not goal_step and not completion and background is None
            and not task_actions and not retry and not host_card):
        from . import trust_taint
        from .shared import _ClaudePreflight
        if (type(native_context) is _ClaudePreflight and native_context.call_id
                and native_context.live(host) and not trust_taint.tainted(host.agent)
                and approval_offlist.source(host)['type'] in ('owner_remote', 'owner_terminal')):
            shared_call = ('shared-claude', native_context.call_id, native_context.session, native_context.turn[0],
                           native_context.process.pid, cwd, tool, approvals.input_digest(inp),
                           approval_level.level(host.preferences, host.st), initial_grant, card_turn.revocations(host))
            repeat = shared_call
    if (repeat and not grant_info and gone is not None and not gone.done() and approval_offlist.source(host)['type'] in ('owner_remote', 'owner_terminal')
            and (hit := approval_repeat.take(host, repeat)) is not None):
        result = approval_repeat.allowed(host, hit, tool, inp, state_subject, receipt)
        if shared_call and result['behavior'] == 'allow' and isinstance(receipt, dict):
            receipt['verified_once'] = True
        return result
    if shared_call and not grant_info:
        repeat = None
    turn = repeat and (host._task_id() and host._approval_live_authority(), getattr(host.agent, 'cur_send', None))
    default_hold = False
    if (not uv and not initial_grant and not host_card and settings_context is None
            and background is None and not goal_card and not goal_step and task_actions is None
            and (floor := policy_registry.default_review(tool, inp))):
        typed = approval_offlist.source(host)
        here = _seam_cwd(host, cwd)
        checked = await asyncio.to_thread(approval_offlist.decide, host, tool, inp, here, typed)
        if checked[0] != 'allow':
            return await approval_offlist.answer(host, tool, inp, here, src=typed, receipt=receipt, denial=checked,
                                                 state_subject=state_subject)
        if typed.get('trust') != 'owner' or not state_subject.live(host):
            return refused('off_list_write_external', 'No eligible owner request for this action.')
        uv = floor == 'uv'
        default_hold = True
    listed = default_hold or goal_card or bool(uv) or task_actions is not None or tool in (approval_offlist.NATIVE_CARDS if harness_permission
                                                              else approval_offlist.CARD_LIST)
    if not listed and (harness_permission or tool not in policy_registry.HOST_TOOLS):
        return await approval_offlist.answer(host, tool, inp, cwd, receipt=receipt, settings_context=settings_context,
                                             background=background, fingerprint=headless_fingerprint, src=headless_src,
                                             state_subject=state_subject)
    # Host commands that are not on the list add no second permission layer.
    # Native permission requests reach this adapter only after the harness asks.
    if not harness_permission and not listed and tool in policy_registry.HOST_TOOLS and task_actions is None:
        from . import application_ingress
        result = application_ingress.ordinary(host, tool, inp)
        if not state_subject.live(host):
            return refused('state_authority_changed', 'Controller state changed; no operation confirmed.')
        if result['behavior'] != 'allow':
            if result['reason'] == 'application_ingress_unverified':
                application_ingress.refused(host, tool)
            return refused(result['reason'], 'No live authenticated application request; no operation executed.')
        if isinstance(receipt, dict):
            receipt.update(reason='harness', approval_card_shown=False)
        return result
    if uv and not goal_card and not host_card_input(tool, inp) and (zero := approval_level.zero_card(
            host, tool, background=background, settings_context=settings_context, only=only,
            task_actions=task_actions, bounded_context=bounded_context)):
        return await full_access_allow(host, tool, inp, cwd, zero, triggers=triggers, fingerprint=fingerprint,
                                       background=background, state_subject=state_subject, receipt=receipt,
                                       grant_info=grant_info, gone=gone, native_context=native_context,
                                       child_request=child_request, refused=refused, blocked_source=blocked_source)
    if not host._approvers():
        return refused('no_device', '没有能批准的已配对手机 / No paired remote can approve this request.')
    # Only concrete Host executors own these historical display/proof strings.
    # Native tool parameters may contain a model-authored summary: always show
    # their actual canonical arguments instead of trusting that field.
    host_summary = goal_card or (not harness_permission and tool in ('agentj mail workflow-grant','agentj automation grant','agentj hook owner-channel','agentj secret grant','AuthRescue','AgentJBoundedPlan','agentj notify allow','agentj unlock-self',
                                                 'agentj google youtube upload')
                    and isinstance(inp.get('summary'),str))
    # Privacy scanning is awaited I/O. Pin the request's real subject before
    # yielding; an old native request cannot bind to the next owner turn.
    if settings_context is None:
        host._task_id()  # initialize the existing task epoch before its snapshot
    request_agent = host.agent
    channel_send = getattr(request_agent, 'cur_send', None)
    request_origin = None if settings_context else copy.deepcopy(approval_review.snapshot(host))
    request_typed = approval_offlist.source(host, settings_context=settings_context, background=background)
    issued = None if settings_context else issued if type(issued) is card_turn.Issued else card_turn.capture(
        host, request_origin, request_typed, harness=bool(harness_permission and child_request is None and background is None))
    request_authority = settings_context.binding if settings_context else issued.strict
    child_wait = (child_request is not None and child_request.child is not None and child_request.child.background
                  and child_request.call is not None and isinstance(child_request.launch, claude_children.Launch))
    root_wait = (native_context.root_wait if type(native_context) is PermissionContext and issued is not None
                 and issued.owner and child_request is None else None)
    # The claimed MCP socket and exact native tool ID identify one live waiter.
    # An expired card resolves only its own future; this call remains pending.
    renew = (harness_permission and not (host_card or goal_card or goal_step or settings_context
            or task_actions is not None or bounded_context or retry or completion)
            and type(native_context) is PermissionContext and native_context.wait_id is not None
            and gone is not None and (child_wait or root_wait is not None)
            and only is None and background is None and not grant_info)
    if renew:
        inp = json.loads(input_json)

    def subject_live():
        return (state_subject.live(host) and not host.stopped() and not host.stopping.is_set()
                and (not initial_grant or approval_level.active_grant(host) == initial_grant)
                and not blocked_source()
                and allowed_request(host, child=child_request)
                and (child_request is None or child_request.live())
                and (gone is None or not gone.done())
                and (not goal_step or host.goals.steps.authorizes(step_agent, request_send))
                and (native_context is None or native_context.live(host))
                and (not renew or root_wait is None or root_wait())
                and (settings_context.live(host) if settings_context else card_turn.live(host, issued, child=child_request if renew else None)))
    if not subject_live():
        return refused('authority_changed', 'Request authority changed; no operation executed.')
    from . import action_policy, peer_guard

    async def projector():
        index = await asyncio.to_thread(peer_guard.SecretIndex.build, workdir=cwd or os.getcwd(), fragment_size=8)
        await asyncio.to_thread(index.require_complete)
        normalizer = await asyncio.to_thread(action_policy.display_normalizer, lang=host.lang, workdir=cwd, index=index)
        return index, normalizer

    try:
        # Use one complete inventory for each card's display, never for the actual tool input.
        secret_index, display = await projector()
        if not harness_permission and tool == 'agentj secret grant':
            from .owner_grant import typed_plan_display
            display = typed_plan_display(inp, display)
        safe_input = display(inp)
        if (goal_card or retry) and safe_input != inp:
            return refused('invalid_display', 'Cannot show the exact tool input safely.')
        raw_summary = safe_input['summary'] if host_summary else tool + '\n' + (('Working directory: '+cwd+'\n') if native_context else '') + approval_review.canonical(safe_input)
        if tool == 'SandboxOnce' and not harness_permission:
            from . import fence
            raw_summary = fence.once_card_text(getattr(host, 'lang', 'zh'), inp.get('reason')) + '\n' + raw_summary
    except OSError as exc:
        if str(exc) == 'local_secret_scan_incomplete':
            return refused('invalid_display', '本地密钥扫描不完整，已拒绝 / local secret scan incomplete; refused')
        return refused('invalid_display', '无法安全显示请求，未执行 / Request cannot be displayed safely; no operation executed.')
    except (ValueError, TypeError, RecursionError):
        return refused('invalid_display', '无法安全显示请求，未执行 / Request cannot be displayed safely; no operation executed.')
    if not subject_live():
        return refused('authority_changed', 'Request authority changed; no operation executed.')
    if len(raw_summary.encode()) > 24000:
        return refused('too_large', '审批内容过长，无法完整显示 / Approval is too large to display.')
    # JSON serialization already quotes controls. Avoid a second regex pass
    # that can eat unrelated query/form effects such as &scope=write.
    summary = raw_summary
    if isinstance(origin, str) and origin.strip() and not (goal_card or retry):
        summary += '\n' + ' '.join(origin.split())[:120]
    if len(summary.encode()) > 24000:
        return refused('too_large', '审批内容过长，无法完整显示 / Approval is too large to display.')
    plan_scope = None
    if task_actions is not None:
        try:
            plan_scope, lines = task_scope(host,tool,inp,task_actions,task_target,secret_index=secret_index)
            summary += '\n具体动作 / Exact actions:\n' + '\n'.join(str(i+1)+'. '+line for i,line in enumerate(lines))
        except (ValueError, TypeError, KeyError, RecursionError):
            return refused('invalid_plan','任务动作清单无效 / Invalid task action plan.')
    if len(summary.encode()) > 24000 or (plan_scope is not None and len(summary.encode())+len(plan_scope.encode()) > 14000):
        return refused('too_large','审批清单过长，无法完整显示 / Approval plan is too large to display.')
    # Preserve the Host-owned Settings source record independently of display.
    origin_summary = summary
    try:
        # Freeze the exact complete wire text before either signature digest.
        # bind must not project it again or truncate executable input details.
        summary = approval_review.display_text(summary, display)
        trigger = approval_review.display_text(', '.join(triggers), display)[:440] if triggers else ''
        if goal_card and summary != inp["summary"]:
            return refused('invalid_display', 'Cannot display the exact goal plan safely.')
        if retry and not _retry_display_matches(tool, cwd, inp, summary):
            return refused('invalid_display', 'Cannot show the exact tool input safely.')
    except OSError as exc:
        if str(exc) == 'local_secret_scan_incomplete':
            return refused('invalid_display', '本地密钥扫描不完整，已拒绝 / local secret scan incomplete; refused')
        return refused('invalid_display', '无法安全显示请求，未执行 / Request cannot be displayed safely; no operation executed.')
    except (ValueError, TypeError, RecursionError):
        return refused('invalid_display', '无法安全显示请求，未执行 / Request cannot be displayed safely; no operation executed.')
    if len(summary.encode('utf-8')) > 24000 or (plan_scope is not None and len(summary.encode('utf-8'))+len(plan_scope.encode('utf-8')) > 14000):
        return refused('too_large','审批清单过长，无法完整显示 / Approval plan is too large to display.')
    digest = approvals.shown_digest(tool, summary)
    isha = approvals.input_digest(inp)

    async def issue(previous):
        normalizer = display
        if previous is not None:
            if confirmed_outbound or (fingerprint and uv):
                decision, reason, key = await asyncio.to_thread(
                    approval_offlist.decide, host, tool, inp, _seam_cwd(host, cwd), request_typed)
                if decision != 'allow':
                    zh, en = approval_offlist._REFUSALS[key]
                    return refused(reason, zh.format(**request_typed) + ' / ' + en.format(**request_typed))
            try:
                _, normalizer = await projector()
                if (normalizer(inp) != safe_input
                        or approval_review.display_text(origin_summary, normalizer) != summary
                        or approval_review.display_text(', '.join(triggers), normalizer)[:440] != trigger):
                    raise ValueError('display changed')
            except (OSError, ValueError, TypeError, RecursionError):
                return refused('invalid_display', '无法安全重新显示请求 / Request can no longer be displayed safely.')
            if not subject_live():
                return refused('agent_gone' if gone.done() else 'authority_changed',
                               'Request authority changed; no operation executed.')
        rid = secrets.token_hex(16)
        deadline = time.monotonic() + (ttl or host.ask_ttl)
        a = Ask(rid, tool, summary, digest, inp, isha, deadline,
                asyncio.get_running_loop().create_future(), require_passkey=uv,
                only=only, host_card=host_card, settings_session=settings_session,
                reason=tool)
        if paid:
            a.cats = ['spend']
        a.state_subject = state_subject
        a.request_gone = gone
        a.list_model = True
        a.close_intent = bool(harness_permission and not task_actions and not bounded_context
                              and tool != 'AskUserQuestion')
        a.confirmation_trigger = trigger
        a.confirmed_outbound = confirmed_outbound
        a._list_display_snapshot = summary
        a.display_normalizer = normalizer
        a.settings_context = settings_context
        a.list_resume_context = resume_context
        a.task_scope = plan_scope
        a.tg_plan_only = task_actions is not None
        a.bounded_plan = bounded_context
        # 0304 QA scene 3: a host-summary card (host-authored text, verbatim) may carry a host-built one-line front
        # (title / reason, zh + en). Display only: it joins the signed envelope; the details stay the exact summary.
        a.front = ({k: v for k, v in front.items() if k in ('title', 'title_en', 'reason', 'reason_en') and isinstance(v, str)}
                   if (host_summary or (not harness_permission and tool == 'agentj config')
                       or (tool == 'agentj mail send' and inp.get('friend_handoff'))) and isinstance(front, dict) else None)
        if bounded_context is not None:
            bounded_context.rid = a.rid
        # A source label never grants authority. Unknown/external labels are retained
        # honestly; the paired signature and (for list entries) fresh UV decide.
        approval_review.bind(host, a, origin=settings_context.origin(origin_summary) if settings_context else request_origin,
                             typed=request_typed)
        if previous is not None and any(a.envelope[k] != value for k, value in previous.envelope.items()
                                        if k not in ('request_id', 'revision', 'nonce', 'expires_at')):
            return refused('invalid_display', '无法安全重新显示请求 / Request can no longer be displayed safely.')
        a.card_issued = issued
        if renew:
            a.parked_wait_live = subject_live
        a.review_request_source = approval_review.digest(request_origin) if request_origin is not None else approval_review.digest(approval_review.snapshot(host))
        if goal_step and not goal_card:
            host.goals.steps.mark_approval(request_agent, request_send)
        host.asks[rid] = a
        base = dict(rid=rid, agent=getattr(host.agent,'kind','?'), tool=tool,
                    input_sha256=isha, shown_sha256=digest, cats=[])
        host.st.log('ask', id=rid, tool=tool, kind='danger' if uv else 'low', tier='uv' if uv else 'hold',
                    source_type=request_typed['type'], trust=request_typed['trust'], card=True)
        host.activity('ask', id=rid, tool=tool, cats=[], summary=summary, task=host.task_label)
        host.emit('ask', id=rid, tool=tool, summary=summary)
        a.delivery_subject_live = subject_live
        if any(getattr(s, 'ask_receipt', False) is True for s in getattr(host, 'sessions', {}).values()):
            from . import approval_delivery
            remind = previous is None and (request_typed['type'] in ('owner_remote', 'owner_terminal') or settings_context is not None)
            host._post(approval_delivery.deliver_observed, host, a, remind)
        else:
            host._post(lambda fn: host._send_ready(lambda s: fn(s) if not only or only == s.device else None),
                       lambda s: host._ask_msg(a,s))
        host.status_changed()
        if previous is None:
            # ADR-0269 E4 counts one interruption per request, including across native waiter renewals.
            host._interrupt('cards', face=uv)
            host.push_notify('ask')
            if request_typed['type'] == 'owner_channel' and callable(getattr(channel_send, 'on_card', None)):
                from . import owner_channels
                host._bg(owner_channels.tell_pending(host, channel_send, a), 'owner_card_notice')
        if isinstance(receipt,dict):
            receipt.update(id=rid, reason='pending', approval_card_shown=None)
        try:
            waits = {a.fut, a.review_pause} | ({gone} if gone is not None else set())
            while True:
                left = max(0, a.deadline - time.monotonic())
                done, _ = await asyncio.wait(waits, timeout=min(left, .5) if renew else left,
                                             return_when=asyncio.FIRST_COMPLETED)
                if done or time.monotonic() >= a.deadline or (renew and not subject_live()):
                    break
            if not state_subject.live(host):
                return state_changed(host, a)
            if gone is not None and gone.done():
                decision,did,sk,sig = 'deny',None,None,None
                reason = 'agent_gone'
            elif a.review_pause in done and not a.fut.done():
                if child_request is None and not (goal_card or goal_step):
                    return host._park(a,base,summary,host._park_key(tool,isha),None,why='question')
                decision,did,sk,sig = 'deny',None,None,None
                reason = 'authority_changed'
            elif a.fut in done:
                decision,did,sk,sig = a.fut.result()
                reason = getattr(a, 'nonapproval_reason', None) or (
                    'device' if did else 'estop' if host.stopped() else getattr(a, 'withdrawn', None) or 'serve_stop')
            else:
                decision,did,sk,sig = 'deny',None,None,None
                reason = 'authority_changed' if renew and not subject_live() else 'timeout'
            if not a.fut.done():
                a.fut.set_result((decision,did,sk,sig))
            # Never turn a task grant, parked old grant, or a simulated answer into UV.
            if decision == 'allow' and time.monotonic() >= a.deadline and not getattr(a, 'parked_accepted_in_time', False):
                decision,reason = 'deny','timeout'
                did = sk = sig = None
            if decision == 'allow' and (reason != 'device' or not sk or host.st.sign_key(did) != sk
                    or not subject_live()
                    or (uv and not a.uv_ok) or (native_context is not None and not native_context.live(host))
                    or (settings_context is not None and not settings_context.live(host))):
                decision,reason = 'deny','authority_changed'
        finally:
            if not a.parked:
                host.asks.pop(rid,None)
            if renew:
                a.parked_wait_live = None
                if not a.parked:
                    a.delivery_subject_live = lambda: False
                    a.display_normalizer = None
        if not state_subject.live(host):
            return state_changed(host, a)
        approval_review.finished(host,a,decision,reason)
        if renew:
            # Even after expiry this card cannot dispatch a main-thread retry.
            a.review_waiter_ended = False
        if getattr(a,'answer_v',None) == 2:
            base.update(shown_sha256=a.answer_digest, approval_v=2)
        recorded = state_subject.record(host,**base,decision=decision,reason=reason,device=did,sign_pub=sk,sig=sig,
            task_scope=a.task_scope,task_uv=bool(uv and a.uv_ok) if a.task_scope else None,
            task_id=host._task_id() if a.task_scope else None)
        if recorded is None or not state_subject.live(host):
            return state_changed(host, a)
        host.st.log('ask_done',id=rid,tool=tool,decision=decision,reason=reason,device=did)
        host.activity('decision',id=rid,tool=tool,result=decision,reason=reason,cats=[],summary=summary)
        host.emit('ask_done',id=rid,result=decision,reason=reason,device=did)
        done_frame = {'t':'ask_done','id':rid,'result':decision,'reason':reason}
        if reason in ('timeout', 'agent_gone'):
            a.unavailable_receipt = done_frame
        from . import provenance
        # This is only an offer to send a new signed request asking the same Agent
        # to check and re-request. It does not authorize the old action or replay it.
        a.offer_renewal = (reason == 'timeout' and a.fut.result()[0] == 'deny'
            and gone is not None and harness_permission and background is None
            and not host_card and not grant_info and task_actions is None
            and request_typed['type'] in ('owner_remote', 'owner_terminal')
            and request_origin is not None and request_origin.get('verified') is True and not request_origin.get('suspicious')
            and provenance._REQUEST.get() is provenance._UNSET and provenance._shared_child(request_agent) is provenance._UNSET
            and type(native_context) is not PermissionContext)
        if reason in ('dismissed', 'verification_failed'):
            done_frame['result'] = 'gone'  # Older remotes already render this as ended.
            done_frame['why'] = getattr(a, 'verification_why', None) or reason
            a.unavailable_receipt = done_frame
        if renew and reason == 'timeout' and a.fut.result() == ('deny', None, None, None):
            a.parked_renewal = (asyncio.get_running_loop().create_future(), subject_live)
        host._post(host._send_ready, lambda s: (unavailable_receipt(host, a) or done_frame)
                   if not only or only == s.device else None)
        host.status_changed()
        return a, decision, reason, did, sk, sig

    if renew:
        await host._perm_send(native_context.writer, {'t': 'park', 'id': native_context.wait_id})
        if not subject_live():
            return refused('authority_changed', 'Request authority changed; no operation executed.')
    previous = None
    while True:
        result = await issue(previous)
        if isinstance(result, dict):
            return result
        a, decision, reason, did, sk, sig = result
        renewal = getattr(a, 'parked_renewal', None)
        if renewal is None:
            break
        requested, _ = renewal
        parked = host.__dict__.setdefault('_approval_parked_waits', {})
        parked[a.rid] = a
        refresh_at = time.monotonic() + PARKED_RENEW_GRACE
        was_offline = False
        try:
            while subject_live() and host._approvers():
                online = bool(host._online_approvers())
                if online and (requested.done() or was_offline or time.monotonic() >= refresh_at):
                    break
                was_offline |= not online
                # A reconnect needs a fresh actionable card even if it has no old card in memory.
                wake = {gone} if requested.done() else {gone, requested}
                await asyncio.wait(wake, timeout=.5, return_when=asyncio.FIRST_COMPLETED)
            else:
                reason = 'agent_gone' if gone.done() else 'authority_changed'
                break
        finally:
            parked.pop(a.rid, None)
            a.parked_renewal = None
        previous = a
    if isinstance(receipt,dict):
        receipt.update(reason=reason,approval_card_shown=None)
    if goal_step and not goal_card and decision != "allow":
        host.goals.steps.mark_approval(request_agent, request_send, denied=True)
    if decision == 'allow':
        if repeat and a.uv_ok and request_typed['type'] in ('owner_remote', 'owner_terminal'):
            if shared_call:
                if isinstance(receipt, dict):
                    receipt['preflight'] = (repeat, a.rid, did, sk, *turn)
            else:
                approval_repeat.note(host, repeat, a.rid, did, sk, *turn)
        if a.settings_session is not None:
            from . import auth_settings_uv
            auth_settings_uv.mint(host,a.settings_session,a)
        result = {'behavior':'allow','updatedInput':inp}
        if (a.uv_ok and isinstance(receipt, dict) and harness_permission and tool == 'Bash'
                and request_typed['type'] in ('owner_remote', 'owner_terminal')):
            receipt['verified_once'] = True
        if grant_info:
            result['grant_info'] = proof(host,a,did,sk,sig)
        return result
    messages = {'device':'主人在手机上拒绝了 / The owner denied this request.',
                'timeout':'确认已过期，未执行 / Approval expired; no operation executed.',
                'agent_gone':'原请求已结束，这次确认未生效 / The original request ended before this confirmation could apply.'}
    from . import refusal_intent
    if reason in ('dismissed', 'verification_failed'):
        message = refusal_intent.message(reason, 'zh') + ' / ' + refusal_intent.message(reason, 'en')
    else:
        message = messages.get(reason, '确认已失效，未执行 / Approval is no longer valid; no operation executed.')
    return {'behavior':'deny','reason':reason,'message':message, **refusal_intent.outcome_fields(reason)}


def host_card_input(tool, inp):
    """A friend handoff is an outbound message, not one of the four fingerprint kinds: its card stays."""
    return tool == 'agentj mail send' and isinstance(inp, dict) and bool(inp.get('friend_handoff'))


async def full_access_allow(host, tool, inp, cwd, grant, *, triggers, fingerprint, background, state_subject,
                            receipt, grant_info, gone, native_context, child_request, refused, blocked_source):
    """vr-full-allow-zero-card-1220c (2026-12-20): a fingerprint-list step under live signed Full access from the
    owner / a verified host turn / owner-created work runs without a card or UV. The existing refusals (credential
    files, private state, unresolved launchers) still apply first; every allow is audited as reason level_harness with the grant id."""
    from . import approval_level, approval_offlist

    def live():
        return (state_subject.live(host) and not host.stopped() and not host.stopping.is_set()
                and approval_level.active_grant(host) == grant and not blocked_source()
                and (gone is None or not gone.done())
                and (native_context is None or native_context.live(host))
                and (child_request is None or child_request.live()))
    if not live():
        return refused('authority_changed', 'Request authority changed; no operation executed.')
    src = approval_offlist.source(host, background=background)
    decision, reason, key = await asyncio.to_thread(approval_offlist.decide, host, tool, inp, _seam_cwd(host, cwd),
                                                    src)
    if not live():
        return refused('authority_changed', 'Request authority changed; no operation executed.')
    if decision != 'allow':
        zh, en = approval_offlist._REFUSALS[key]
        return refused(reason, zh.format(**src) + ' / ' + en.format(**src))
    shape = fingerprint or (', '.join(str(t) for t in triggers)[:120] if triggers else tool)
    # The existing signed-level audit shape: `agentj approvals --verify` follows `grant` to the approval_set control.
    recorded = await asyncio.to_thread(approval_offlist._record, host, tool, inp, 'allow', 'level_harness',
                                       state_subject, src, '[full access: no card]', grant=grant, auto='level')
    if recorded is None or not live() or approval_level.zero_card(host, tool, background=background) != grant:
        return refused('authority_changed', 'Request authority changed; no operation executed.')
    rid, agent = recorded
    host.st.log('ask_done', id=rid, agent=agent, tool=tool, decision='allow', reason='level_harness', card=False,
                uv=False, grant=grant, source_type=src.get('type'), trust=src.get('trust'),
                shape=approval_offlist.log_shape(shape))
    if isinstance(receipt, dict):
        # The host's answer is final for this call: the native Claude / Codex dialog is answered, not shown (no 2nd card).
        receipt.update(id=rid, reason='level_harness', approval_card_shown=False, source=src.get('type'),
                       verified_once=True)
    result = {'behavior': 'allow', 'updatedInput': inp}
    if grant_info:
        signer = approval_level.signers(host.st).get(approval_level.KEY) or {}
        device = signer.get('device')
        result['grant_info'] = {'rid': rid, 'device': device, 'sign_pub': host.st.sign_key(device) if device else None,
                                'uv': False, 'full_access': grant}
    return result


async def security(host, req):
    """CLI account unlink consent, bound to the exact current private record hash."""
    from . import cloud
    if req.get('command') != 'agentj unlink':
        return {'ok':False,'error':'shape'}
    before = cloud.read_cloud(host.st)
    target = approval_review.digest(before)
    if req.get('target_sha256') != target:
        return {'ok':False,'error':'target_changed'}
    answer = await host.ask('agentj unlink', {'target_sha256':target,
        'account':str((before or {}).get('tenant',{}).get('slug','unlinked'))}, grant_info=True)
    proof = answer.get('grant_info') or {}
    from . import approval_level
    allowed = (answer.get('behavior') == 'allow'
               and (proof.get('uv') is True or approval_level.zero_card_proof(host, proof))
               and proof.get('sign_pub') and host.st.sign_key(proof.get('device')) == proof.get('sign_pub')
               and approval_review.digest(cloud.read_cloud(host.st)) == target
               and not host.stopped() and not host.stopping.is_set())
    return {'ok':bool(allowed),'error':None if allowed else 'uv_or_target_changed'}


def task_scope(host, tool, inp, steps, target, *, secret_index=None):
    """Legacy exact-action plans keep their signed scope and object seals, no effect UV."""
    if secret_index is None:
        from . import peer_guard
        secret_index = peer_guard.SecretIndex.build(workdir=(host.agent_cfg or {}).get('dir') or os.getcwd(), fragment_size=8)
    secret_index.require_complete()
    from . import bounded_plan, danger
    if not isinstance(steps,list) or not 1 <= len(steps) <= 12:
        raise ValueError('plan size')
    actions,lines,bindings = [],[],{}
    for step in steps:
        if not isinstance(step,dict) or set(step) != {'tool','input'} or not isinstance(step['input'],dict):
            raise ValueError('plan shape')
        name, data = step['tool'],step['input']
        if not isinstance(name,str) or uv_list.required(name,data):
            raise ValueError('listed commands require their own UV')
        if name == 'Bash':
            command=data.get('command')
            if not isinstance(command,str) or any(char in command for char in ('$', '`', '*', '?', '[', '{', '\n')):
                raise ValueError('dynamic plan operand')
            parsed=danger.lex(command)
            forbidden=set(danger._SHELLS)|{'python','python3','node','ruby','perl','php','eval','source','.','xargs','find'}
            if not parsed or any(c.subst or any(p.name in forbidden for p in danger.unwrap(c)) for c in parsed):
                raise ValueError('unbounded plan program')
        sha=approvals.input_digest(data)
        seal=bounded_plan.shell_seal(name,data,(host.agent_cfg or {}).get('dir'),host.__dict__.setdefault('_plan_seal_key',secrets.token_bytes(32)))
        bindings[name+':'+sha]=seal
        actions.append({'tool':name,'input_sha256':sha,'class':host._task_class(name,danger.Verdict())})
        raw_line=name+' '+approval_review.canonical(data)
        if len(raw_line.encode()) > 1000:
            raise ValueError('plan display too large')
        line=approval_review.safe_text(raw_line,1000)
        lines.append(line)
    if not any(a['tool']==tool and a['input_sha256']==approvals.input_digest(inp) for a in actions):
        raise ValueError('first action absent')
    if len({(a['tool'],a['input_sha256']) for a in actions}) != len(actions):
        raise ValueError('duplicate step')
    scope=json.dumps({'task':host._task_id(),'actions':actions,'target':target,'uv':False,'expires':int(time.time())+600,
        'display_steps':lines,'object_bindings':bindings},sort_keys=True,separators=(',',':'))
    if len(scope.encode())+sum(len(line.encode()) for line in lines)>14000:
        raise ValueError('plan too large')
    return scope,lines


def proof(host, ask, device, signing_key, signature):
    """Exact original signed result, also used by a one-use question continuation."""
    from . import wire
    info={'rid':ask.rid,'device':device,'sign_pub':signing_key,'uv':bool(ask.require_passkey and ask.uv_ok),
          **({'approval_v':2,'envelope':copy.deepcopy(ask.envelope)} if getattr(ask,'answer_v',None)==2 else {})}
    if getattr(ask,'fa',None):
        info.update(fa=copy.deepcopy(ask.fa),sig=wire.b64u(signature),summary=ask.summary,kind=ask.pk_kind,channel=host.channel)
    return info


def bind_resume(host, ask, send, device, signing_key, signature):
    """A Host-created retry Send is an object capability, never a client field."""
    if (not state_live(host, ask) or not getattr(ask,'list_model',False) or getattr(ask,'bounded_plan',None) is not None
            or not getattr(ask,'review_event',None) or not signing_key
            or host.st.sign_key(device)!=signing_key or (ask.require_passkey and not ask.uv_ok)):
        return
    records=host.__dict__.setdefault('_uv_list_resumes',{})
    records[ask.rid]={'ask':ask,'send':send,'state':host.st,'agent':host.agent,'channel':host.channel,
        'session':str(host.hist.epoch),'task_epoch':host.__dict__.get('task_epoch'),'deadline':ask.deadline,'device':device,'key':signing_key,
        'context':ask.list_resume_context,'proof':proof(host,ask,device,signing_key,signature)}
    while len(records)>64:
        records.pop(next(iter(records)))


def take_resume(host, tool, inp, uv, context, settings_session):
    records=host.__dict__.setdefault('_uv_list_resumes',{})
    current=getattr(host.agent,'cur_send',None)
    now=time.monotonic()
    for rid,record in list(records.items()):
        ask=record['ask']
        if (not state_live(host, ask) or now>=record['deadline'] or record['state'] is not host.st or record['agent'] is not host.agent
                or record['channel']!=host.channel or record['session']!=str(host.hist.epoch)
                or record['task_epoch']!=host.__dict__.get('task_epoch')
                or host.st.sign_key(record['device'])!=record['key']):
            records.pop(rid,None)
            continue
        if current is not record['send'] or tool!=ask.tool or approvals.input_digest(inp)!=ask.input_sha:
            continue
        if (context!=record['context'] or settings_session is not ask.settings_session
                or uv!=ask.require_passkey or rid!=ask.rid or not ask.fut.done()
                or ask.fut.result()[:3]!=('allow',record['device'],record['key'])
                or (uv and (not ask.uv_ok or record['proof'].get('uv') is not True))):
            records.pop(rid,None)
            continue
        records.pop(rid,None)  # Consume before returning; no await can race a second invocation.
        host.st.log('approval_continuation',id=rid,tool=tool,device=record['device'],input_sha256=ask.input_sha)
        return copy.deepcopy(record['proof'])
    return None
