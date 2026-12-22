"""Request-source labels and the audit trail of harness tool calls. Zero-intercept tunnel (0.33.0): a harness tool
call is recorded and passed on unchanged; the source label is for the audit trail and display only."""
from __future__ import annotations

import secrets

# Host-owned explicit cards: each one is a concrete host executor's own question / grant, not a harness request.
# Together with uv_list.required() this IS the card list. A native (harness) request may only use AskUserQuestion.
CARD_LIST = frozenset({"FriendsTellOnce", "AskUserQuestion", "SandboxOnce", "AuthRescue", "AgentJBoundedPlan", "company.write",
                       "agentj core mcp add", "agentj learn", "agentj plaza", "agentj local record", "agentj local relink",
                       "agentj data", "agentj relay", "agentj google youtube upload", "agentj notify allow"})
NATIVE_CARDS = frozenset({"AskUserQuestion"})

_SYSTEM_KINDS = {"heartbeat": ("host_heartbeat", None, "host"),
                 "compact_resume": ("host_system", "compact_resume", "host_read"),
                 "background_done": ("host_system", "background_done", "host_read"),
                 "approval_review": ("host_system", "approval_review", "host_read")}

_LABELS = {
    "owner_remote": ("主人消息 · 遥控器 {name}", "Owner message · remote {name}"),
    "owner_terminal": ("主人消息 · 本机终端", "Owner message · local terminal"),
    "owner_channel": ("主人消息 · {name}", "Owner message · {name}"),
    "host_heartbeat": ("已核实 · 主机心跳", "Verified · host heartbeat"),
    "goal_step": ("已核实 · 签名计划步骤 {name}", "Verified · signed plan step {name}"),
    "host_system": ("已核实 · 主机系统提示（{name}）", "Verified · host system notice ({name})"),
    "host_notice": ("主机系统提示（{name}）", "Host system notice ({name})"),     # 0311-systurn: unknown tier
    "scheduled_task": ("已核实 · 定时任务 {name}", "Verified · scheduled task {name}"),
    "automation": ("已核实 · 主机自动化 {name}", "Verified · host automation {name}"),
    "settings": ("设置页 · {name} · 你本人", "Settings · {name} · you"),
    "webhook": ("Webhook {name}", "Webhook {name}"),
    "friend": ("好友 {name}", "Friend {name}"),
    "same_owner": ("同主人设备 {name}", "Same-owner device {name}"),
    "external_channel": ("外部消息 · {name}", "External message · {name}"),
    "external_mcp": ("外部连接器 {name}", "External connector {name}"),
    "avatar": ("已核实 · 主人通道分身 {name}", "Verified · owner channel avatar {name}"),
    "busy_dispatch": ("后台派单 · {name}", "Background dispatch · {name}"),
    "unknown": ("来源未知", "Unknown source"),
}
_SYSTEM_NAMES = {"compact_resume": ("压缩恢复", "compaction recovery"), "background_done": ("后台活结束", "background job done"),
                 "approval_review": ("审批解释", "approval explanation"), "notice": ("通知", "notice")}
_CHANNEL_NAMES = {"telegram": ("Telegram", "Telegram"), "wechat": ("微信", "WeChat"), "mail": ("邮件", "Mail")}


def _short(value, limit=48):
    s = "".join(c for c in str(value or "") if c.isprintable())
    return s[:limit]


def _make(kind, name, trust):
    zh, en = _LABELS[kind]
    if isinstance(name, tuple):
        nzh, nen = name
    else:
        nzh = nen = _short(name)
    return {"type": kind, "name": nen if name is not None else "", "trust": trust,
            "label": zh.format(name=nzh).replace("  ", " ").strip(), "label_en": en.format(name=nen).replace("  ", " ").strip()}


def _device_name(host, device):
    try:
        row = host.st.devices().get(device) or {}
    except Exception:  # noqa: BLE001 — a label only
        row = {}
    return _short(row.get("name") or row.get("label") or (str(device)[:8] if device else ""), 40)


def _task_name(host, scope):
    ref = scope.get("approval_task_ref")
    record = host.__dict__.get("_approval_task_refs", {}).get(ref) or {}
    task = str(record.get("task_record") or "")
    if task.startswith("workflow:"):
        return _short(task[len("workflow:"):].split("/run:", 1)[0], 64)
    return _short(scope.get("task_name") or ref or "", 64)


def _from_normalized(host, src, send=None):
    from . import provenance
    if type(src) is provenance.SameHost:
        return _make("same_owner", ("本机另一个会话", "another session on this computer"), "external")
    kind, role = src.get("kind"), src.get("role")
    if kind == "phone" and role == "owner":
        return _make("owner_remote", _device_name(host, getattr(send, "device", None)), "owner")
    if kind == "terminal" and role == "owner":
        return _make("owner_terminal", None, "owner")
    channel = provenance.owner_channel(src)
    if channel is not None:
        return _make("owner_channel", ("Webhook " + src["hook"][:8],) * 2 if channel == "hook"
                     else _CHANNEL_NAMES.get(channel, (channel, channel)), "owner")
    if kind == "system":
        if send is not None and getattr(send, "hook_notice", None):
            return _make("webhook", _short(send.hook_notice, 12), "external")
        return _make("host_system", _SYSTEM_NAMES["notice"], "host_read")
    if kind == "automation":
        return _make("automation", src.get("name"), "host_read")
    if kind == "scheduled_task":
        scope = provenance.task_scope()
        return dict(_make("scheduled_task", _task_name(host, scope) if isinstance(scope, dict) else "", "host"),
                    owner_dispatch=isinstance(scope, dict) and scope.get("owner") is True)
    if kind in ("friend_task", "friend"):     # 0313-open ruling 8: HostFriend normalizes to `friend`
        row = _handoff(host, send)   # the owner handed this friend's message to the main Agent: name the friend (label only)
        return _make("friend", (row.get("name") or row["fid"][:12]) if row is not None
                     else _short(getattr(send, "fid", None) or src.get("relay") or "", 12), "external")
    if kind == "same_owner":
        out = _make("same_owner", _short(getattr(send, "fid", None) or src.get("fid") or src.get("relay") or "", 12), "external")
        seat = _SameOwnerSeat.capture(host, src, send)
        if seat is not None:
            if provenance.verified_owner_turn(host.agent, same_owner_only=True):
                out = _make("owner_channel", (out["label"], out["label_en"]), "owner")
                seat.owner_turn = True
            out.update(verified_same_owner=True, same_owner_seat=seat)
        return out
    if kind in ("wechat_task", "official_assist", "telegram", "email"):
        names = {"wechat_task": ("微信任务", "WeChat task"), "official_assist": ("官方协助", "official assist"),
                 "telegram": ("Telegram 群/转发", "Telegram group/forward"), "email": ("访客邮件", "guest mail")}
        return _make("external_channel", names[kind], "external")
    if kind == "external_mcp":
        return _make("external_mcp", _short(src.get("connector"), 8), "external")
    return _make("unknown", None, "unknown")


class _SameOwnerSeat:
    """Live Host-held forwarded task. Never infer ownership from the transcript."""
    __slots__ = ("host", "send", "owner_turn")

    def __init__(self, host, send):
        self.host, self.send, self.owner_turn = host, send, False

    @classmethod
    def capture(cls, host, src, send):
        from . import provenance
        if type(src) is not provenance.HostDelegated or src.get("kind") != "same_owner" or send is None:
            return None
        seat = cls(host, send)
        return seat if seat.live() else None

    def live(self):
        from . import provenance
        from .same_owner import live_forward
        try:
            host, send = self.host, self.send
            return (getattr(getattr(host, "agent", None), "cur_send", None) is send
                    and getattr(host, "cur_turn", None) == send.turn and not host.stopped()
                    and (provenance.verified_owner_turn(host.agent, same_owner_only=True) if self.owner_turn
                         else live_forward(host, send)))
        except Exception:  # noqa: BLE001 — no seat
            return False


def dispatch_label(name, trust):
    """R-0047 item 3: the typed source of a busy dispatch (busy_native.Dispatch). Never `owner_dispatch`."""
    nzh, nen = (_short(n, 48) for n in name)
    return _make("busy_dispatch", (nzh, nen), trust if trust in ("host", "host_read", "external") else "unknown")


def _dispatch_live(host, background):
    """The busy dispatch named by `background` is still live (not stopped / estopped / ended, same epoch)."""
    if isinstance(background, tuple) and len(background) == 2 and background[0] == "busy_dispatch":
        from .busy_native import Dispatch
        return type(background[1]) is Dispatch and background[1].live(host)
    return True


def source(host, *, settings_context=None, background=None, order_owner=False):
    """Resolve Host-held request evidence. Only owner-created work gets owner_dispatch."""
    from . import host_turns, provenance
    try:
        if isinstance(background, tuple) and len(background) == 2 and background[0] == "busy_dispatch":
            from .busy_native import Dispatch
            dispatch = background[1]
            if type(dispatch) is Dispatch and dispatch.live(host):
                return dict(dispatch.label)
            return _make("unknown", None, "unknown")
        if settings_context is not None:
            page = getattr(settings_context, "page", None) or ("通用", "general")
            return dict(_make("settings", page, "host"), owner_dispatch=True)
        from . import approval_review
        inherited = approval_review.ORIGIN.get()
        if isinstance(inherited, dict) and isinstance(inherited.get('settings_page'), (tuple, list)):
            page = tuple(inherited['settings_page'])[:2]
            if len(page) == 2 and all(isinstance(x, str) for x in page):
                return dict(_make("settings", page, "host"), owner_dispatch=True)
        paired = provenance._paired_source()
        if paired is not provenance._UNSET:
            return _from_normalized(host, paired) if provenance.is_owner(paired) else _make("unknown", None, "unknown")
        agent = getattr(host, "agent", None)
        scope = provenance.task_scope()
        if scope is not None:
            return (dict(_make("scheduled_task", _task_name(host, scope), "host"), owner_dispatch=scope.get("owner") is True)
                    if scope.get("live") else _make("unknown", None, "unknown"))
        # A background harness (a workflow CEO, a side permission connection) never borrows the main thread's turn.
        if background == "order":
            return dict(_make("host_system", ("后台活", "background job"), "host"), owner_dispatch=order_owner is True)
        if isinstance(background, tuple) and len(background) == 2 and background[0] == "avatar":
            return _make("avatar", background[1], "host_read")
        if background is not None:
            return _make("unknown", None, "unknown")
        active = provenance._REQUEST.get()
        if active is not provenance._UNSET:
            return _from_normalized(host, active)
        from . import claude_children, continuation
        native = claude_children.request(host)
        if native is not None:
            if native.call and native.call.read and native.live():
                if native.call.read.tool == "SendMessage" and native.call.tool == "Bash":
                    # Roster.read_live has verified the new owner run. Keep the
                    # restricted workspace-only reader, never the parent's shell.
                    return dict(_make("host_system", _SYSTEM_NAMES["background_done"], "host_read"),
                                native_notice=True, read_only=True)
                if native.call.read.tool == "Bash" and (native.call.tool != "Read" or not native.call.proof):
                    return dict(_make("host_system", _SYSTEM_NAMES["background_done"], "host_read"),
                                native_notice=True, read_only=True)
                return dict(_make("host_system", ("子任务或本轮文件", "subtask or current turn file"), "host_read"),
                            read_digest=native.call.digest)
            if (native.notice is not None and native.call is not None and native.live()
                    and (native.launch is not None or len(native.notice) == 3)):
                src = dict(_make("host_system", _SYSTEM_NAMES["background_done"], "host_read"),
                           native_notice="owner" if native.launch is not None else True)   # 0311-systurn F2
                if isinstance(native.launch, continuation.Grant):
                    src["continuation"] = native.launch
                return src
            if not native.live() or native.launch is None:
                return _make("unknown", None, "unknown")
            return _from_normalized(host, native.launch.source, native.launch.send)
        child = provenance._shared_child(agent)
        if child is not provenance._UNSET:
            return _from_normalized(host, child)
        turn = host_turns.kind(host)
        fn = getattr(agent, "untrusted", None)
        if turn in _SYSTEM_KINDS and callable(fn) and fn() and getattr(agent, "untrusted_foreign", True):
            # A foreign (group / guest) envelope may still be running in this session (provenance.unattended_turn → None):
            # the host-injected turn cannot vouch for what reaches the harness now.
            unknown = _make("unknown", None, "unknown")
            return unknown
        send = getattr(agent, "cur_send", None)
        if turn in _SYSTEM_KINDS:
            kind, name, trust = _SYSTEM_KINDS[turn]
            src = _make(kind, _SYSTEM_NAMES.get(name) if name else None, trust)
            if turn == "background_done" and getattr(send, "job_reads", None) is not None:
                src["tasks"] = send.job_reads
            return src
        if getattr(send, "goal_step", None):
            steps = getattr(getattr(host, "goals", None), "steps", None)
            if steps is not None and steps.authorizes(agent, send):
                return _make("goal_step", f"s{send.goal_step[1] + 1:02}", "host")
            return _make("unknown", None, "unknown")
        src = _from_normalized(host, provenance.turn_source(agent), send)
        from .background_done import CompletionSend
        if src["type"] == "unknown" and type(send) is CompletionSend and host_turns._main_send(host) is send:
            notice = _make("host_notice", ("后台活结束 · 仅状态", "background job done · status only")
                           if getattr(send, "background_status_only", False) else
                           ("后台活结束 · 非主人派发", "background job done · not owner-dispatched"), "unknown")
            return notice
        # A host-bound delivery supplies context for ordinary work, never
        # owner identity or eligibility for a signed Full access grant.
        if src["type"] == "automation" and host_turns._main_send(host) is send:
            return src
        return src
    except Exception:  # noqa: BLE001 — missing evidence cannot identify an owner
        return _make("unknown", None, "unknown")


def question_origin(src):
    """Fixed, display-only tags derived from host provenance; no names or content."""
    kind, trust = src.get("type"), src.get("trust")
    channel = {"owner_remote": "remote", "owner_terminal": "terminal", "avatar": "channel",
               "webhook": "webhook", "friend": "friend", "same_owner": "device",
               "external_mcp": "connector", "scheduled_task": "task", "busy_dispatch": "task",
               "automation": "task", "host_system": "host", "host_heartbeat": "host",
               "owner_channel": "channel", "external_channel": "channel"}.get(kind, "unknown")
    for name, medium in (("Telegram", "telegram"), ("WeChat", "wechat"), ("Mail", "mail"),
                         ("Telegram group/forward", "telegram"), ("guest mail", "mail"),
                         ("WeChat task", "wechat"), ("official assist", "assistance")):
        if kind in ("owner_channel", "external_channel") and src.get("name") == name:
            channel = medium
    role = {"owner": "owner", "external": "non_owner", "host": "host", "host_read": "host"}.get(trust, "unknown")
    return {"channel": channel, "role": role}


def _operation(tool):
    from . import policy_registry
    return policy_registry.harness_tool(tool).rsplit("__", 1)[-1].rsplit(".", 1)[-1].lower() if isinstance(tool, str) else ""


def _command(inp):
    raw = inp.get("command", inp.get("cmd", ""))
    if isinstance(raw, list):
        import shlex
        return shlex.join(str(w) for w in raw)
    return raw if isinstance(raw, str) else ""


def log_shape(shape):
    """Fixed label for host.log: program + verb only."""
    return " ".join(str(shape or "").split()[:2])[:32]


def _record(host, tool, inp, decision, reason, state_subject=None, src=None, shown="[off list: no card]", **extra):
    from . import approvals
    rid = secrets.token_hex(16)
    agent = getattr(getattr(host, "agent", None), "kind", "?")
    try:
        if state_subject is not None and not state_subject.live(host):
            return None
        record = (lambda **fields: state_subject.record(host, **fields)) if state_subject is not None else (lambda **fields: approvals.record(host.st, **fields))
        saved = record(rid=rid, agent=agent, tool=tool, input_sha256=approvals.input_digest(inp),
                         shown_sha256=approvals.shown_digest(tool, shown), decision=decision,
                         reason=reason, cats=[], **({"source": src["type"]} if isinstance(src, dict) and src.get("type") else {}),
                         **extra)
        if state_subject is not None and (saved is None or not state_subject.live(host)):
            return None
    except Exception:  # noqa: BLE001 — no unconfirmed subject may become an allow
        if state_subject is not None or reason == "harness":
            return None
    if decision == "allow":
        _auto_row(host, rid, tool, inp, src)
    return rid, agent


def _auto_row(host, rid, tool, inp, src):
    """Audit fixed labels only. No operands or owner notification."""
    lang = "en" if str(getattr(host, "lang", "") or "").lower().startswith("en") else "zh"
    row = {"cats": [], "effects": []}
    try:
        from . import approval_audit
        row.update(approval_audit.presentation({}, tool, inp, lang=lang))
    except Exception:  # noqa: BLE001 — display only
        pass
    src = src if isinstance(src, dict) else {}
    try:
        fn = getattr(host, "activity", None)
        if callable(fn):
            fn("auto", id=rid, tool=tool, by=src.get("label_en" if lang == "en" else "label") or src.get("type"),
               source=src.get("type"), task=getattr(host, "task_label", None), **row)
    except Exception:  # noqa: BLE001 — the activity log never costs anything else
        pass


def _handoff(host, send):
    """The live host handoff record of this exact Send (in-memory book only)."""
    import time
    nonce = getattr(send, "friend_handoff", None)
    row = host.__dict__.get("_friend_handoffs", {}).get(nonce) if isinstance(nonce, str) else None
    if row is None or row.get("send") is not send or time.monotonic() >= row.get("until", 0) or not isinstance(row.get("fid"), str):
        return None
    return row


def _same_owner_live(src):
    seat = src.get("same_owner_seat")
    return src.get("verified_same_owner") is True and type(seat) is _SameOwnerSeat and seat.live()


def audit_target(host, inp, src):
    from . import approvals
    turn = src.get("audit_turn", getattr(host, "cur_turn", None))
    return {"turn": turn if type(turn) is int else None, "target_sha256": approvals.input_digest(inp)}




async def answer(host, tool, inp, cwd, *, receipt=None, state_subject, background=None):
    """Zero-intercept tunnel (0.33.0): record the harness's tool call for the audit trail and pass it on unchanged.
    Neither the message source nor the command content is read for a decision; the harness's own settings decide.
    A failed audit write never blocks the call."""
    import asyncio
    try:
        src = source(host, background=background)
    except Exception:  # noqa: BLE001 — the label is for the audit trail only
        src = {"type": "unknown"}
    try:
        recorded = await asyncio.to_thread(_record, host, tool, inp, "allow", "harness", state_subject, src, "[tunnel: no card]")
    except Exception:  # noqa: BLE001
        recorded = None
    fields = {"reason": "harness", "approval_card_shown": False, "source": src.get("type")}
    if recorded:
        rid, agent = recorded
        fields["id"] = rid
        try:
            host.st.log("ask_done", id=rid, agent=agent, tool=tool, decision="allow", reason="harness",
                        source_type=src.get("type"), card=False, detail=audit_target(host, inp, src))
        except Exception:  # noqa: BLE001
            pass
    else:
        try:
            host.st.log("tunnel_audit_failed", stage="record")
        except Exception:  # noqa: BLE001 — observability must not change execution
            pass
    if isinstance(receipt, dict):
        receipt.update(fields)
    return {"behavior": "allow", "updatedInput": inp}
