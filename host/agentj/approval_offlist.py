"""ADR-0307. Audit every off-list decision without issuing a card."""
from __future__ import annotations

import os
import re
import secrets
from . import host_turns, uv_list   # 0313-secret-run: the credential refusal names agentj secret run
try:
    from .refusal_intent import DETACHED_BASH
except ImportError:  # a 0.30.21/0.30.22 /update check imports this beside its old refusal_intent
    DETACHED_BASH = ("busy run --detach 未启动。", "busy run --detach did not start.")

# Host-owned explicit cards: each one is a concrete host executor's own question / grant, not a harness request.
# Together with uv_list.required() this IS the card list. A native (harness) request may only use AskUserQuestion.
CARD_LIST = frozenset({"FriendsTellOnce", "AskUserQuestion", "SandboxOnce", "AuthRescue", "AgentJBoundedPlan", "company.write",
                       "agentj core mcp add", "agentj learn", "agentj plaza", "agentj local record", "agentj local relink",
                       "agentj data", "agentj relay", "agentj google youtube upload", "agentj notify allow", "agentj unlock-self"})
NATIVE_CARDS = frozenset({"AskUserQuestion"})

TRUST = ("owner", "host", "host_read", "external", "unknown")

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
        out = _make("friend", _short(getattr(send, "fid", None) or src.get("relay") or "", 12), "external")
        row = _handoff(host, send)
        if row is not None:     # the owner signed 「交给主 Agent 来办」 for this friend's message (friend_handoff.mark)
            out = _make("friend", row.get("name") or row["fid"][:12], "external")
            if kind == "friend_task":
                out["handoff_fid"] = row["fid"]
        return out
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


def _systurn(host, src):
    """0313: a host system turn may also read what this conversation's owner turns touched (_Touched)."""
    snap = _touched_snapshot(host)
    if snap is not None and (snap[0] or snap[1]):
        src["touched"] = snap
    return src


def _artifacts(src, send, attr):
    """Resolve raw Host registrations off-loop at read time."""
    raw = getattr(send, attr, None)
    if raw:
        src["artifacts"] = (attr, tuple(raw))
    return src


MOUNT_ROOTS = (("/Volumes", 2), ("/media", 3), ("/run/media", 3))
_HOMELIKE = ("users", "home", "appdata", "library")
_MEDIA = {".png": b"\x89PNG\r\n\x1a\n", ".jpg": b"\xff\xd8\xff", ".jpeg": b"\xff\xd8\xff"}
MEDIA_MAX = 20 << 20


def media_clean(path) -> bool:
    """own_clean's no-follow walk and file checks (≤ MEDIA_MAX); the bytes start with the suffix's magic."""
    import stat as _stat
    from pathlib import Path
    magic = _MEDIA.get(os.path.splitext(path)[1].lower())
    if not magic:
        return False
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in Path(path).parts[1:-1]:
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nxt
        f = os.open(Path(path).name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(f, "rb") as stream:
            st = os.fstat(stream.fileno())
            if not _stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != os.getuid() or st.st_size > MEDIA_MAX:
                return False
            return stream.read(8).startswith(magic)
    except Exception:  # noqa: BLE001
        return False
    finally:
        os.close(fd)


def _clean(real, cwd, image) -> bool:
    from .background_done import own_clean
    if os.path.splitext(real)[1].lower() in _MEDIA:
        return image and media_clean(real)
    return own_clean(real, cwd)


def _bad_part(x):
    return x.startswith(".") or x.lower() in ("credentials", "secrets")


def output_folder(up, cwd, host=None) -> bool:
    """Dedicated HOME or mounted output folder, excluding private trees."""
    from .host_turns import _within
    home = os.path.realpath(os.path.expanduser("~"))
    if not os.path.isabs(up) or up != os.path.normpath(up) or up == os.path.realpath(cwd or os.sep):
        return False
    if _within(home, up) or any(_within(r, up) or _within(up, r) for r in _private_roots(host)):
        return False
    if up.startswith(home + os.sep):
        return not any(_bad_part(x) for x in os.path.relpath(up, home).split(os.sep))
    for root, depth in MOUNT_ROOTS:
        if up.startswith(root + os.sep):
            parts = os.path.relpath(up, root).split(os.sep)
            return len(parts) >= depth and not any(_bad_part(x) or x.lower() in _HOMELIKE for x in parts)
    return False


def _kind(real, image, home=None):
    """#450 text suffixes; PNG / JPEG only for Read and (with `home`) only outside HOME (r2 N2 / N3)."""
    from .background_done import _SUFFIX
    return real.lower().endswith(_SUFFIX) or (image and os.path.splitext(real)[1].lower() in _MEDIA
                                              and not (home and real.startswith(home + os.sep)))


def _sibling(real, folders, image):
    return (os.path.dirname(real) in folders and not os.path.basename(real).startswith(".")
            and _kind(real, image, os.path.realpath(os.path.expanduser("~"))))


class _Art:
    """Revalidate each attachment identity and scan report bytes on every read."""

    def __init__(self, raw, cwd, host=None):
        kind, items = raw
        self.cwd, self.files, self.folders = cwd, {}, set()
        self.attachments = {}
        self.report_dirs = set()
        self.blocked_report = False
        if kind == "notify_paths":
            self.attachments = {item[0]: item for item in items}
            return
        for item in items:
            path, ident = (item, None) if isinstance(item, str) else (item[0], tuple(item[1:]))
            if kind in ("report_paths", "report_checks") and isinstance(path, str) and path:
                check = os.path.join(cwd, path)  # relative registrations can only restrict, never add a root
                self.report_dirs.add(os.path.dirname(os.path.normpath(check)))
                self.report_dirs.add(os.path.dirname(os.path.realpath(check)))
            if kind == "report_checks":  # foreign completion: restrictions only, never a file or directory grant
                continue
            if not isinstance(path, str) or not os.path.isabs(path) or os.path.realpath(path) != os.path.normpath(path):
                continue
            path = os.path.normpath(path)
            self.files[path] = ident
            if kind == "report_paths" and output_folder(os.path.dirname(path), cwd, host):
                self.folders.add(os.path.dirname(path))

    def attachment(self, path, image):
        from .notify import attachment_identity
        ident = self.attachments[path]
        return (attachment_identity(path) == ident and _clean(path, self.cwd, image)
                and attachment_identity(path) == ident)

    def file(self, real, image=False):
        if real not in self.files and not _sibling(real, self.folders, image):
            return False
        ident = self.files.get(real)
        try:
            if ident and (lambda st: (st.st_dev, st.st_ino))(os.lstat(real)) != ident:
                return False
        except OSError:
            return False
        return _clean(real, self.cwd, image)


# ------------------------------------------------------------------ 0313: what this conversation's owner turns touched
TOUCHED_MAX = 256


def _touched_book(host, create=False):
    """Per main agent object + history epoch, in-process; /clear drops it."""
    import threading
    agent, epoch = getattr(host, "agent", None), str(getattr(getattr(host, "hist", None), "epoch", ""))
    book = host.__dict__.get("_touched_paths") if host is not None else None
    if book is None or book["agent"] is not agent or book["epoch"] != epoch:
        if not create or agent is None:
            return None
        book = {"agent": agent, "epoch": epoch, "files": {}, "folders": {}, "lock": threading.Lock()}
        host.__dict__["_touched_paths"] = book
    return book


def note_touched(host, tool, inp, cwd):
    """Remember only clean owner file tools and listed directories outside the workspace."""
    from . import danger
    from .host_turns import _within
    try:
        home, work = os.path.realpath(os.path.expanduser("~")), os.path.realpath(cwd or os.sep)
        files, folders = [], []
        for word, is_dir in _touch_words(tool, inp)[:256]:
            if (word.startswith("-") or any(c in word for c in "\n\x00*?[$`") or ".." in word.split("/")
                    or "/" not in word and not word.startswith("~")):
                continue
            path = os.path.normpath(_expand(word, cwd, home))
            if (not os.path.lexists(path) or os.path.realpath(path) != path or _within(path, work)
                    or danger.cred_path(path) or _private(host, path)):
                continue
            if is_dir and os.path.isdir(path) and output_folder(path, cwd, host):
                folders.append(path)
            elif not is_dir and os.path.isfile(path):
                files.append(path)
        book = (files or folders) and _touched_book(host, create=True)
        if not book:
            return
        with book["lock"]:
            for rows, items in ((book["files"], files), (book["folders"], folders)):
                for item in items:
                    rows.pop(item, None)
                    rows[item] = True
                    while len(rows) > TOUCHED_MAX:
                        rows.pop(next(iter(rows)))
    except Exception:  # noqa: BLE001
        pass


def _touch_words(tool, inp):
    from . import danger
    op = _operation(tool)
    if op in ("read", "read_file", "file_read", "edit", "multiedit", "write", "write_file", "notebookedit"):
        if "__" in tool or "." in tool:
            return []
        return [(inp.get(k), False) for k in _PATH_KEYS[:4] if isinstance(inp.get(k), str)]
    out = []
    if op in _SHELL_TOOLS:
        for command in danger.lex(_command(inp)):
            for s in danger.unwrap(command):
                if s.name in ("ls", "cd"):
                    out += [(w, True) for w in s.args if not w.startswith("-")]
    return out


def _touched_snapshot(host):
    book = _touched_book(host)
    if book is None:
        return None
    with book["lock"]:
        return tuple(book["files"]), tuple(book["folders"])


class _Touched:
    def __init__(self, snap, cwd):
        self.cwd, self.files, self.folders = cwd, set(snap[0]), set(snap[1])

    def file(self, real, image=False):
        return real in self.files and _kind(real, image) and _clean(real, self.cwd, image)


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


def _handoff(host, send):
    """The live host handoff record of this exact Send (in-memory book only; friend_handoff.current re-checks on use)."""
    import time
    nonce = getattr(send, "friend_handoff", None)
    row = host.__dict__.get("_friend_handoffs", {}).get(nonce) if isinstance(nonce, str) else None
    if row is None or row.get("send") is not send or time.monotonic() >= row.get("until", 0) or not isinstance(row.get("fid"), str):
        return None
    return row


def _handoff_reply(src, tool, inp):
    """In an owner-handed friend turn, exactly one plain `agentj friends tell <that friend> --reply-to <mid> …`."""
    from . import danger
    fid = src.get("handoff_fid")
    if not fid or _operation(tool) not in _SHELL_TOOLS:
        return False
    commands = danger.lex(_command(inp))
    if len(commands) != 1:
        return False
    c = commands[0]
    if c.subst or c.heredoc or c.ins or c.piped or c.redirs or getattr(c, "owner", None) is not None:
        return False
    simples = danger.unwrap(c)
    if len(simples) != 1:
        return False
    x = simples[0]
    return (x.name == "agentj" and not x.ins and not x.redirs and not x.flags and c.words[:1] == ["agentj"]
            and len(x.args) == 6 and x.args[:2] == ["friends", "tell"] and x.args[2] == fid and x.args[3] == "--reply-to"
            and not x.args[4].startswith("-") and not x.args[5].startswith("-"))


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
                if native.launch is not None:
                    _systurn(host, src)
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
            if turn == "background_done" and (paths := getattr(agent.cur_send, "report_paths", None)):
                unknown["artifacts"] = ("report_checks", tuple(paths))
            return unknown
        send = getattr(agent, "cur_send", None)
        if turn in _SYSTEM_KINDS:
            kind, name, trust = _SYSTEM_KINDS[turn]
            src = _artifacts(_make(kind, _SYSTEM_NAMES.get(name) if name else None, trust), send, "report_paths")
            if turn == "background_done" and getattr(send, "job_reads", None) is not None:
                src["tasks"] = send.job_reads
            return _systurn(host, src) if turn in ("background_done", "compact_resume") else src
        if getattr(send, "goal_step", None):
            steps = getattr(getattr(host, "goals", None), "steps", None)
            if steps is not None and steps.authorizes(agent, send):
                return _make("goal_step", f"s{send.goal_step[1] + 1:02}", "host")
            return _make("unknown", None, "unknown")
        src = _from_normalized(host, provenance.turn_source(agent), send)
        if src["type"] == "host_system" and src["trust"] == "host_read" and provenance.unattended_turn(agent) == "system":
            _systurn(host, src)
        from .background_done import CompletionSend
        if src["type"] == "unknown" and type(send) is CompletionSend and host_turns._main_send(host) is send:
            notice = _make("host_notice", ("后台活结束 · 仅状态", "background job done · status only")
                           if getattr(send, "background_status_only", False) else
                           ("后台活结束 · 非主人派发", "background job done · not owner-dispatched"), "unknown")
            if paths := getattr(send, "report_paths", None):
                notice["artifacts"] = ("report_checks", tuple(paths))
            return notice
        # A host-bound delivery supplies context for ordinary work, never
        # owner identity or eligibility for a signed Full access grant.
        if src["type"] in ("webhook", "automation", "friend", "external_channel"):
            from . import routine
            if routine.current(host) is not None:
                src.update(trust="host_read", routine=True)
        if src["type"] == "automation" and host_turns._main_send(host) is send:
            return _artifacts(src, send, "notify_paths")
        return src
    except Exception:  # noqa: BLE001 — missing evidence cannot identify an owner
        return _make("unknown", None, "unknown")


# ------------------------------------------------------------------ what the request touches
_PATH_KEYS = ("file_path", "filePath", "path", "notebook_path", "filename", "absolute_path", "workdir", "cwd")
_SHELL_TOOLS = ("bash", "exec_command", "shell_command", "execute_command", "shell", "monitor")


def _operation(tool):
    from . import policy_registry
    return policy_registry.harness_tool(tool).rsplit("__", 1)[-1].rsplit(".", 1)[-1].lower() if isinstance(tool, str) else ""


def _command(inp):
    raw = inp.get("command", inp.get("cmd", ""))
    if isinstance(raw, list):
        import shlex
        return shlex.join(str(w) for w in raw)
    return raw if isinstance(raw, str) else ""


def _words(tool, inp):
    """Include nested commands, redirects and all potential path fields."""
    from . import danger
    out = [inp.get(k) for k in _PATH_KEYS if isinstance(inp.get(k), str)]
    if _operation(tool) in ('apply_patch', 'applypatch'):
        # A batch must retain the same credential and private-state checks as a single Edit.
        patch = inp.get('patch', inp.get('input', inp.get('command', '')))
        out.extend(re.findall(r'^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$', str(patch), re.M))
    text = _command(inp) if _operation(tool) in _SHELL_TOOLS else ""
    if text:
        try:
            for command in danger.lex(text):
                out += list(command.words) + list(getattr(command, "redirs", []) or [])
                for simple in danger.unwrap(command):
                    out += [simple.name] + list(simple.args) + list(getattr(simple, "redirs", []) or [])
        except Exception:  # noqa: BLE001 — an unparseable command still gets the raw-text scan below
            pass
    return [w for w in out if isinstance(w, str) and w], text


def _private_roots(host):
    roots = []
    state = getattr(getattr(host, "st", None), "root", None)
    if state is not None:
        roots.append(os.path.realpath(str(state)))
    return roots


def _expand(word, cwd, home):
    for prefix in ("${HOME}/", "$HOME/"):
        if word.startswith(prefix):
            word = "~/" + word[len(prefix):]
    if word.startswith("~/") or word == "~":
        word = home + word[1:]
    if not os.path.isabs(word):
        word = os.path.join(cwd or os.sep, word)
    return word


def _host_redacted_log(host, real):
    """The closed list of host-written, redacted files a turn may read: host.log (diagnostic_log.record) only."""
    st = getattr(host, "st", None)
    try:
        path = str(st.log_path)
        if real != os.path.realpath(path):
            return False
        row = os.lstat(path)
        import stat
        return stat.S_ISREG(row.st_mode) and row.st_nlink == 1
    except Exception:  # noqa: BLE001
        return False


def sensitive(host, tool, inp, cwd, *, continuation=False):
    """Deny credential stores and private state except explicitly redacted logs."""
    from . import danger, uv_list
    try:
        if uv_list.credential_reads(tool, inp, host=host, cwd=cwd):
            return "credential"
    except Exception:  # noqa: BLE001 — fail closed
        return "credential"
    return _sensitive_operands(host, tool, inp, cwd, danger.cred_path, continuation=continuation)


def _sensitive_operands(host, tool, inp, cwd, credential_path, *, continuation=False):
    """Use identical expansion and real paths at the native and Host boundaries."""
    home = (uv_list.host_environment(host).get("HOME") if host is not None else None) or os.path.expanduser("~")
    words, text = _words(tool, inp)
    roots = _private_roots(host)
    import glob as _glob
    expanded = []
    for word in words:
        parts = {word} | {word.split(sep, 1)[1] for sep in ("=", "@") if sep in word}
        for part in list(parts):
            if any(c in part for c in "*?[") and "$" not in part:
                pattern = _expand(part, cwd, home)
                try:
                    parts |= set(_glob.glob(pattern, recursive=False)[:256])
                except Exception:  # noqa: BLE001
                    return "credential"
        expanded += [p for p in parts if p]
    for word in expanded:
        if credential_path(word):
            return "credential"
        if any(c in word for c in "\n\x00") or word.startswith("-"):
            continue
        # A bare word (a program name, a flag value) is a path only when it names something that exists here.
        if "/" not in word and not word.startswith(("~", ".")) and not os.path.lexists(os.path.join(cwd or os.sep, word)):
            continue
        path = os.path.normpath(_expand(word, cwd, home))
        real = os.path.realpath(path)
        if credential_path(real):
            return "credential"
        for root in roots:
            for candidate in {path, real}:
                if candidate == root or candidate.startswith(root.rstrip(os.sep) + os.sep):
                    if continuation or not _host_redacted_log(host, real):
                        return "private_state"
    # Raw-text scan: a state path spelled through a variable, a glob or a quote the lexer split differently.
    if text:
        flat = text.replace("${HOME}", home).replace("$HOME", home).replace("~/", home + "/")
        for root in roots:
            if root in flat:
                rest = flat.split(root, 1)[1]
                tail = rest.split()[0] if rest.split() else ""
                if continuation or not _host_redacted_log(host, os.path.realpath(root + tail.strip("'\""))):
                    return "private_state"
    return None


_REFUSALS = {
    "detached_bash": DETACHED_BASH,
    "report": ("主机无法确认这份后台报告可以安全读取，已拦下读取，没有发送确认卡。",
               "The host could not verify that this background report is safe to read. It blocked the read without a card."),
    "credential": ("凭据文件不能由工具直接读取（不弹卡，也不执行）。请走既有凭据入口按名称使用。" + uv_list.RUN_ZH,
                   "Credential files cannot be read by a tool (no card, not executed). Use the configured credential entry by name. "
                   + uv_list.RUN_EN),
    "private_state": ("Agent J 自己的状态目录（登录资料、账户日志、后台原始输出）不能直接读取（不弹卡，也不执行）；"
                      "需要诊断请用 agentj 的只读命令或 host.log。",
                      "Agent J's private state directory (login profiles, account logs, raw job output) cannot be read "
                      "directly (no card, not executed); use agentj's read-only commands or host.log."),
    "unresolved_execution": ("看不懂这条启动命令实际执行什么，未执行（不弹卡）。", "Cannot resolve what this launcher executes; not run (no card)."),
    "write": ("这一轮来自「{label}」。这项操作超出了该来源允许的范围。主机已拦下操作，没有弹出确认卡（不是主人拒绝）。"
              "如需继续，请主人在遥控器或本机终端直接下达这项任务。",
              "This turn comes from “{label_en}”. The operation is outside the permitted scope for this source. "
              "The host blocked it without sending a confirmation card. The owner can request it directly from a remote or the local terminal."),
}


_UNOWNED = ("这一轮来自「{label}」，这项后台工作不是主人亲自派发或启用的；花钱 / 不可逆的操作（{shape}）不弹卡，也不执行。"
            "需要的话请主人在主线程里直接说，或由主人亲自派单 / 在手机上启用这个定时任务。",
            "This turn comes from “{label_en}”, background work the owner did not dispatch or enable; a money-moving or "
            "irreversible action ({shape}) is neither carded nor run. If it is needed, the owner can ask in the main "
            "thread, or dispatch the job / enable the scheduled task from the phone.")


def log_shape(shape):
    """Fixed label for host.log: IRREVERSIBLE keys as they are, charge shapes cut to program + verb (security 0310 L1)."""
    from . import uv_list
    if shape in uv_list.IRREVERSIBLE:
        return shape
    return " ".join(str(shape or "").split()[:2])[:32]


async def refuse_unowned(host, tool, inp, src, shape, *, receipt=None):
    """Refuse a fingerprint-list call in background work the owner did not create / start: audited, never a card."""
    import asyncio
    reason = "fingerprint_unowned_" + (src.get("type") or "unknown")
    rid, agent = await asyncio.to_thread(_record, host, tool, inp, "deny", reason)
    host.st.log("ask_done", id=rid, agent=agent, tool=tool, decision="deny", reason=reason,
                source_type=src.get("type"), trust=src.get("trust"), card=False, shape=log_shape(shape))
    if isinstance(receipt, dict):
        receipt.update(id=rid, reason=reason, approval_card_shown=False, source=src.get("type"))
    label = log_shape(shape)
    message = (_UNOWNED[0].format(label=src.get("label", ""), shape=label) + " / "
               + _UNOWNED[1].format(label_en=src.get("label_en", ""), shape=label))
    return {"behavior": "deny", "reason": reason, "message": message}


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
        if state_subject is not None:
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


_LS_FLAGS = frozenset({"-l", "-a", "-A", "-h", "-1", "-la", "-al", "-lh", "-lah", "-alh", "-hl"})
_GIT_STATUS_FLAGS = frozenset({"-s", "--short", "-b", "--branch", "--porcelain", "-sb"})


def _within_any(real, roots):
    from .host_turns import _within
    return any(_within(real, r) for r in roots if isinstance(r, str))


def _private(host, real):
    """security r2 N1: the RESOLVED operand (after any cd) is itself a credential store or in Agent J's state dir."""
    from . import danger
    if danger.cred_path(real):
        return True
    return any(real == r or real.startswith(r.rstrip(os.sep) + os.sep) for r in _private_roots(host))


def _file_ok(word, here, roots, host=None, image=False):
    """A regular, single-link file whose real path is under one of `roots` (no glob / variable: host_turns._path)."""
    import stat
    from .host_turns import _path
    real = _path(word, here)
    if real is None or _private(host, real):
        return False
    for root in roots:
        # A workspace root must not bypass the completion report checks. This is a veto only:
        # a clean file still has to pass the normal scope, link and attachment checks below.
        if isinstance(root, _Art) and root.report_dirs and _within_any(real, roots):
            typed = os.path.normpath(_expand(word, here, os.path.expanduser("~")))
            if os.path.dirname(typed) in root.report_dirs or os.path.dirname(real) in root.report_dirs:
                if typed != real or not _clean(real, root.cwd, image):
                    root.blocked_report = True
                    return False
        if isinstance(root, _Art) and root.attachments:
            typed = os.path.normpath(_expand(word, here, os.path.expanduser("~")))
            if typed in root.attachments:
                return real == typed and root.attachment(typed, image)
            if real in root.attachments:
                return root.attachment(real, image)
    if not _within_any(real, roots):
        return any(isinstance(r, (_Art, _Touched)) and r.file(real, image) for r in roots)
    try:
        row = os.stat(real)
    except OSError:
        return False
    return stat.S_ISREG(row.st_mode) and row.st_nlink == 1


def _dir_ok(word, here, roots, host=None):
    from .host_turns import _path
    real = _path(word, here)
    return (real is not None and os.path.isdir(real) and not _private(host, real)
            and (_within_any(real, roots) or any(isinstance(r, (_Art, _Touched)) and real in r.folders for r in roots)))


def _cd_target(word, here):
    """Reject symlink/.. ambiguity between logical and physical cd."""
    from .host_turns import _path
    real = _path(word, here)
    if real is None:
        return None
    for prefix in ("$HOME/", "${HOME}/"):
        if word.startswith(prefix):
            word = "~/" + word[len(prefix):]
    typed = os.path.normpath(os.path.join(os.path.realpath(here or os.sep), os.path.expanduser(word)))
    return real if typed == real else None


def _quiet(redirs, ok):
    """0313: `2>/dev/null` for host_read / notice only (R-0056); `2>&1` is no target."""
    return not redirs or ok and all(r == "/dev/null" for r in redirs)


def closed_read(host, tool, inp, cwd, trust, extra=None, touched=None, tasks=None, *, system=True):
    """Closed flags and operands. Native notices exclude git."""
    from . import continuation, danger
    if not isinstance(tool, str) or not isinstance(inp, dict):
        return False
    sys_turn = trust in ("host_read", "notice")
    if not cwd:
        # A recovery adapter may not have restored its working directory yet.
        # Only these exact, path-free invocations can be checked without one.
        return system and sys_turn and tool.lower() in _SHELL_TOOLS and _command(inp) in host_turns.DUE_ONLY
    roots = [os.path.realpath(cwd)]
    if extra:
        roots.append(extra if isinstance(extra, _Art) else _Art(extra, cwd, host))
    if trust in ("host_read", "notice"):
        roots += host_turns._skill_roots() + ([_Touched(touched, cwd)] if touched else [])
    op = _operation(tool)
    if op in (host_turns.READ_TOOL.lower(), "read_file", "file_read"):
        if set(inp) - {"file_path", "filePath", "path", "offset", "limit", "pages"}:
            return False
        word = inp.get("file_path") or inp.get("filePath") or inp.get("path")
        return isinstance(word, str) and _file_ok(word, cwd, roots, host, image=True)
    if op not in _SHELL_TOOLS:
        return False
    text = _command(inp)
    commands = danger.lex(text) if text else []
    if not commands:
        return False
    # Reject compound reads from unknown sources. A solitary absolute cd prefix
    # is also how approval_jev.with_cwd represents an adapter's working directory.
    checks = sum(c.words[:1] != ["cd"] for c in commands)
    if not sys_turn and checks > 1:
        return False
    if any(s.name == "cd" for c in commands for s in danger.unwrap(c)):
        if re.search(r"[();\n]|\|\||&>|(?<![&>])&(?![&>])", text):
            return False
        if any(c.piped for c in commands):
            import shlex
            first = commands[0].words
            if (not system or not sys_turn or len(first) != 2 or first[0] != "cd" or not os.path.isabs(first[1])
                    or not text.startswith("cd " + shlex.quote(first[1]) + " && ")
                    or any(c.words[:1] == ["cd"] for c in commands[1:])):
                return False
    filters = {c.words[0] for c in commands if c.words and c.words[0] in host_turns.FILTERS}
    if sys_turn and (filters or len(commands) > 1 or re.search(r"[|;&]", text)):
        # Preserve the handoff pager's stderr merge. No file may be opened for writing.
        line = re.sub(r"(?<!\\)\s2>&1(?=\s*\|)", " ", text)
        if not host_turns.filter_line(line, commands):
            return False
    if filters and (not system or not sys_turn or tool.lower() not in _SHELL_TOOLS
                    or not all(_exe_ok(host, name, cwd) for name in filters)):
        return False
    here = cwd
    for n, command in enumerate(commands):
        if (command.subst or command.heredoc or command.ins or not _quiet(command.redirs, sys_turn)
                or getattr(command, "owner", None) is not None or (command.piped and (n == 0 or not sys_turn))):
            return False
        simples = danger.unwrap(command)
        if len(simples) != 1:
            return False
        s = simples[0]
        if s.ins or not _quiet(s.redirs, sys_turn) or set(s.flags) - ({"piped"} if command.piped else set()) or command.words[:1] != [s.name]:
            return False
        args = list(s.args)
        if s.name in filters:
            operands = host_turns.filter_operands(s)
            if operands is None or (command.piped and operands) or (not command.piped and not operands):
                return False
            # Standalone filters may target a registered report. Compound reads check every
            # source against exactly the same workspace/attachment boundary as cat.
            for word in operands:
                if checks == 1 and not any(isinstance(r, _Art) and host_turns._path(word, here) in r.files
                                           for r in roots):
                    return False
                if not _file_ok(word, here, roots, host):
                    return False
            continue
        if command.piped:
            if s.name not in host_turns.READERS or host_turns._operands(s) != []:
                return False
            continue
        if s.name == "cd":
            if len(args) != 1 or not _dir_ok(args[0], here, roots, host) or _cd_target(args[0], here) is None:
                return False
            here = host_turns._path(args[0], here)
        elif s.name == "pwd":
            if args:
                return False
        elif s.name == host_turns.LIST_DIR:
            flags = [a for a in args if a.startswith("-")]
            if set(flags) - _LS_FLAGS or _private(host, os.path.realpath(here)) or not all(
                    _dir_ok(a, here, roots, host) or _file_ok(a, here, roots, host) for a in args if not a.startswith("-")):
                return False
        elif s.name == "git":
            if trust != "host_read" or args[:1] != ["status"] or set(args[1:]) - _GIT_STATUS_FLAGS:
                return False
        elif s.name == "agentj":
            if trust not in ("host_read", "notice"):
                return False
            shapes = host_turns.AGENTJ_READ + (("busy", "list"),)
            if not any(args == list(p) or args == list(p) + ["--json"] for p in shapes):
                return False
        elif s.name in host_turns.READERS:
            operands = host_turns._operands(s)
            if not operands or not all(_file_ok(w, here, roots, host) for w in operands):
                return False
        elif not (s.name in ("ps", "systemctl") and _exe_ok(host, s.name, cwd)
                  and continuation.task_read(tasks, s.name, args)):
            return False
    return True


_DIAG_LS = frozenset("lahAt1SrdFpinsgoGcuUXv")          # read-only ls letters; never R (recurse) / L / H (follow links)
_DIAG_LS_LONG = frozenset({"--all", "--almost-all", "--human-readable", "--full-time"})
_DIAG_FIND = {"-name": "pattern", "-iname": "pattern", "-path": "pattern", "-type": "type", "-maxdepth": "depth",
              "-mtime": "number", "-size": "size", "-print": None}
_DIAG_SYSTEM = frozenset({"journalctl", "systemctl", "ps", "ls", "find", "cat", "head", "tail", "nl", "wc"})  # + host_turns.FILTERS at call time (old /update check)


def _diag_units():
    """The agentj service and its rescue watchdog, as service.py names them (with and without `.service`)."""
    from . import service
    try:
        names = {service.name()}
        names.add(service.rescue_name(next(iter(names))))
    except Exception:  # noqa: BLE001 — no unit name, no journal
        return frozenset()
    return frozenset(names | {n + ".service" for n in names})


def _journal_ok(args):
    import re
    units, seen, i, n_units = _diag_units(), set(), 0, 0
    since = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?: [0-9]{2}:[0-9]{2}(?::[0-9]{2})?)?")
    while i < len(args):
        a, v = args[i], (args[i + 1] if i + 1 < len(args) else None)
        if a in ("--user", "--no-pager") and a not in seen:
            seen.add(a); i += 1
        elif a == "-u" and v in units and n_units < 2:
            n_units += 1; i += 2
        elif a == "-n" and "-n" not in seen and v is not None and re.fullmatch(r"[0-9]{1,3}", v) and 1 <= int(v) <= 500:
            seen.add(a); i += 2
        elif a == "--since" and a not in seen and v is not None and since.fullmatch(v):
            seen.add(a); i += 2
        elif a == "-o" and a not in seen and v in ("short", "short-iso"):
            seen.add(a); i += 2
        else:
            return False     # -f, --file, -D, --root, -M, -m, --system, -k, -o json, --cursor-file, writers, abbreviations …
    return {"--user", "--no-pager"} <= seen and n_units >= 1


def _systemctl_ok(args):
    units = _diag_units()
    return len(args) >= 3 and args[2] in units and (args == ["--user", "is-active", args[2]]
                                                    or args == ["--user", "status", args[2], "--no-pager", "-n", "0"])


def _agentj_ok(args):
    from . import host_turns
    return (args in (["status"], ["doctor", "--read-only", "--json"])
            or any(args == list(p) or args == list(p) + ["--json"] for p in host_turns.AGENTJ_READ))


def _ls_ok(args, here, roots, host):
    for a in args:
        if a.startswith("--"):
            if a not in _DIAG_LS_LONG:
                return False
        elif a.startswith("-") and len(a) > 1:
            if set(a[1:]) - _DIAG_LS:
                return False
        elif not (_dir_ok(a, here, roots, host) or _file_ok(a, here, roots, host)):
            return False
    return not _private(host, os.path.realpath(here))


def _find_ok(args, here, roots, host):
    import re
    from .host_turns import _path, _within
    i, starts = 0, []
    while i < len(args) and not args[i].startswith("-"):
        starts.append(args[i]); i += 1
    home = os.path.realpath(os.path.expanduser("~"))
    for word in starts or ["."]:
        real = _path(word, here)
        # Every start point is a working-folder directory that does not hold the home folder or Agent J's state dir
        # (find -P never follows links, but it would list the names of a private tree it starts above).
        if (not _dir_ok(word, here, roots, host) or real is None or _within(home, real)
                or any(_within(r, real) for r in _private_roots(host))):
            return False
    checks = {"pattern": lambda v: not v.startswith("-") and not any(c in v for c in "\n\x00"),
              "type": lambda v: v in ("f", "d", "l"),
              "depth": lambda v: re.fullmatch(r"[0-3]", v) is not None,
              "number": lambda v: re.fullmatch(r"[+-]?[0-9]{1,5}", v) is not None,
              "size": lambda v: re.fullmatch(r"[+-]?[0-9]{1,10}[bcwkMG]?", v) is not None}
    while i < len(args):
        kind = _DIAG_FIND.get(args[i], False)
        if kind is False:
            return False     # -L/-H/-follow, -files0-from, -D, -newer*, -fprint*, -fls, -exec*, -ok*, -delete, ( ! -o …
        if kind is None:
            i += 1
            continue
        if i + 1 >= len(args) or not checks[kind](args[i + 1]):
            return False
        i += 2
    return True


def _log_ok(host, word, here):
    """Exactly the host-owned redacted host.log (_host_redacted_log), named without any symlink on the way."""
    from .host_turns import _path
    real = _path(word, here)
    try:
        for prefix in ("$HOME/", "${HOME}/"):
            if word.startswith(prefix):
                word = "~/" + word[len(prefix):]
        configured = os.path.abspath(str(host.st.log_path))
        # The spelled path itself (lexically) must already be the real path: no symlink in any ancestor.
        typed = os.path.normpath(os.path.join(os.path.realpath(here or os.sep), os.path.expanduser(word)))
    except Exception:  # noqa: BLE001
        return False
    return (real is not None and real == configured == os.path.realpath(configured) == typed
            and _host_redacted_log(host, real))


def _exe_ok(host, name, cwd):
    """Require a trusted installed executable outside the workspace."""
    from . import uv_list
    from .host_turns import _within
    env = uv_list.host_environment(host) if host is not None else os.environ
    work = os.path.realpath(cwd or os.sep)
    for entry in (env.get("PATH") or "").split(os.pathsep):
        if not entry or not os.path.isabs(entry):
            return False
        candidate = os.path.join(entry, name)
        if not (os.path.isfile(candidate) and os.access(candidate, os.X_OK)):
            continue
        real = os.path.realpath(candidate)
        try:
            row = os.stat(real)
        except OSError:
            return False
        if _within(real, work) or row.st_mode & 0o022 or _private(host, real):
            return False
        return row.st_uid == 0 if name in _DIAG_SYSTEM or name in host_turns.FILTERS else row.st_uid in (0, os.getuid())
    return False


_DIAG_PLAIN = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._/=:,+@%-")
_DIAG_GLOB = frozenset("*?[]")
_DIAG_PATTERN_OPS = frozenset({"-name", "-iname", "-path"})


def _diag_tokens(text):
    """Parse one command by positive grammar. Only quoted find patterns may glob."""
    if not isinstance(text, str) or not text or len(text) > 4096:
        return None
    words, globbed, cur, glob, quote, opened = [], [], None, False, None, 0
    for c in text:
        if quote is not None:
            if c == quote:
                quote = None
                if len(cur) == opened:
                    return None          # an empty '' / "" segment: nothing a diagnostic needs
            elif c in _DIAG_PLAIN or c == " " or c in _DIAG_GLOB:
                cur, glob = cur + c, glob or c in _DIAG_GLOB
            else:
                return None
        elif c in "'\"":
            quote, cur = c, cur if cur is not None else ""
            opened = len(cur)
        elif c == " ":
            if cur is not None:
                words.append(cur); globbed.append(glob)
                cur, glob = None, False
        elif c in _DIAG_PLAIN:
            if cur is None and c == "=":
                return None              # zsh (macOS default shell) expands a word-initial `=cmd` to a path
            cur = (cur or "") + c
        else:
            return None
    if quote is not None:
        return None
    if cur is not None:
        words.append(cur); globbed.append(glob)
    if not words or any(w == "" for w in words):
        return None
    return words, globbed


def _diag_command(text, cwd):
    """Allow only the exact approval_jev cwd prefix before a diagnostic."""
    import shlex
    here, rest = cwd, text
    if isinstance(text, str) and text.startswith("cd ") and " && " in text:
        cut = text.rindex(" && ")
        try:
            parts = shlex.split(text[3:cut])
        except ValueError:
            return None
        if len(parts) != 1 or not os.path.isabs(parts[0]) or "cd " + shlex.quote(parts[0]) + " && " != text[:cut + 4]:
            return None
        if not parts[0] == os.path.normpath(parts[0]) == os.path.realpath(parts[0]):
            return None
        here, rest = parts[0], text[cut + 4:]
    parsed = _diag_tokens(rest)
    if parsed is None:
        return None
    words, globbed = parsed
    # A quoted glob only as the argument of a find -name / -iname / -path predicate.
    if any(g and not (words[0] == "find" and i > 0 and words[i - 1] in _DIAG_PATTERN_OPS) for i, g in enumerate(globbed)):
        return None
    return here, rest, words


def closed_diag(host, tool, inp, cwd):
    """R-0056: closed_read's shapes plus the closed diagnostic list, for a verified same-owner device only (decide)."""
    from . import danger, host_turns
    if not isinstance(inp, dict) or not cwd:
        return False
    roots = [os.path.realpath(cwd)]
    op = _operation(tool)
    if op in ("read", "read_file", "file_read"):
        if set(inp) - {"file_path", "filePath", "path", "offset", "limit"}:
            return False
        word = inp.get("file_path") or inp.get("filePath") or inp.get("path")
        return isinstance(word, str) and (_file_ok(word, cwd, roots, host) or _log_ok(host, word, cwd))
    if op not in _SHELL_TOOLS:
        return False
    parsed = _diag_command(_command(inp), cwd)
    if parsed is None:
        return False
    here, rest, words = parsed
    if not _dir_ok(here, cwd, roots, host):
        return False
    here = host_turns._path(here, cwd)
    commands = danger.lex(rest)
    if len(commands) != 1 or list(commands[0].words) != words:
        return False
    for command in commands:
        if (command.subst or command.heredoc or command.ins or command.piped or command.redirs
                or getattr(command, "owner", None) is not None):
            return False
        simples = danger.unwrap(command)
        if len(simples) != 1:
            return False
        s = simples[0]
        if s.ins or s.redirs or s.flags or command.words[:1] != [s.name] or [s.name] + list(s.args) != words:
            return False
        args = list(s.args)
        if not _exe_ok(host, s.name, cwd):
            return False
        if s.name != "find" and any(c in a for a in args for c in "*?["):
            return False     # a quoted glob is only ever a find -name / -iname / -path pattern
        if s.name == "ls":
            ok = _ls_ok(args, here, roots, host)
        elif s.name == "find":
            ok = _find_ok(args, here, roots, host)
        elif s.name == "journalctl":
            ok = _journal_ok(args)
        elif s.name == "systemctl":
            ok = _systemctl_ok(args)
        elif s.name == "agentj":
            ok = _agentj_ok(args)
        elif s.name in host_turns.READERS:
            operands = host_turns._operands(s)      # closed flags: no -f / -F / --follow, no --files0-from
            ok = bool(operands) and all(_file_ok(w, here, roots, host) or _log_ok(host, w, here) for w in operands)
        else:
            ok = False
        if not ok:
            return False
    return True


def _same_owner_live(src):
    seat = src.get("same_owner_seat")
    return src.get("verified_same_owner") is True and type(seat) is _SameOwnerSeat and seat.live()


def ordinary_source(src):
    """Unregistered messages are not owner grants. Explicit read-only jobs retain their scope."""
    return (src.get("type") in ("unknown", "automation") or src.get("trust") == "external"
            or (src.get("type") == "busy_dispatch" and src.get("trust") == "unknown"))


def audit_target(host, inp, src):
    from . import approvals
    turn = src.get("audit_turn", getattr(host, "cur_turn", None))
    return {"turn": turn if type(turn) is int else None, "target_sha256": approvals.input_digest(inp)}


def unknown_read(host, tool, inp, cwd):
    """Reuse the ordinary workspace reader for an unidentified main delivery.
    No owner mapping, inherited authority, shell, or background request.
    """
    if tool != "Read":
        return False
    from . import compose, host_turns, provenance
    send = host_turns._main_send(host)
    return (type(send) is compose.Send and send is getattr(host, "_turn_send", None)
            and send.turn == getattr(host, "cur_turn", None) and send.source == provenance.normalize(None)
            and source(host)["type"] == "unknown" and closed_read(host, tool, inp, cwd, "unknown"))


def decide(host, tool, inp, cwd, src):
    """(decision, reason, message_key) for an off-list request. Pure apart from filesystem stats."""
    from . import danger
    trust = src.get("trust") if src.get("trust") in TRUST else "unknown"
    try:
        if danger.unresolved_execution(tool, inp):
            src["held"] = "opaque"
            from .busy_dispatch import detached_bash_file
            return "deny", "unresolved_execution", "detached_bash" if detached_bash_file(inp) else "unresolved_execution"
        hit = sensitive(host, tool, inp, cwd, continuation="continuation" in src)
    except Exception:  # noqa: BLE001 — fail closed (a refusal, still no card)
        hit = "credential"
    if hit:
        src["held"] = hit
        return "deny", "off_list_" + hit, hit
    if digest := src.get("read_digest"):
        from . import approval_review
        path = inp.get("file_path")
        if tool == "Read" and approval_review.digest(inp) == digest:
            if closed_read(host, tool, inp, cwd, "unknown"):
                return "allow", "off_list_read", None
            if (set(inp) == {"file_path"} and isinstance(path, str) and os.path.isabs(path)
                    and os.path.realpath(path) == path and not _private(host, path)
                    and _kind(path, False) and not _bad_part(os.path.basename(path)) and _clean(path, cwd, False)):
                return "allow", "off_list_read", None
        return "deny", "off_list_write_host_read", "write"
    if grant := src.get("continuation"):
        from . import continuation
        if held := not grant.live() or continuation.restricted(host, tool, inp, cwd, grant, src.get("tasks")):
            src["held"] = held
            return "deny", "off_list_write_host_read", "write"
        return "allow", "off_list_continuation", None
    if trust == "host_read" and src.get("scheduled_read"):
        from . import owner_schedule
        if owner_schedule.read(host.agent, tool, inp) is src["scheduled_read"]:
            return "allow", "off_list_read", None
    if src.get("verified_same_owner") and not _same_owner_live(src):
        return "deny", "off_list_write_external", "write"
    if trust in ("owner", "host") or src.get("routine"):
        return "allow", "off_list", None
    tier = ("notice" if src["native_notice"] == "owner" else "unknown") if src.get("native_notice") else trust
    art = _Art(src["artifacts"], cwd, host) if cwd and src.get("artifacts") else None
    if closed_read(host, tool, inp, cwd, tier, art, src.get("touched") if tier != "unknown" else None,
                   src.get("tasks") if tier == "host_read" else None, system=src.get("type") == "host_system"):
        return "allow", "off_list_read", None
    if art and art.blocked_report:
        src["held"] = "report"
        return "deny", "off_list_report", "report"
    if trust == "external" and _same_owner_live(src) and closed_diag(host, tool, inp, cwd):
        return "allow", "off_list_diag", None
    if _handoff_reply(src, tool, inp):
        return "allow", "off_list_handoff_reply", None
    if ordinary_source(src):
        return "allow", "off_list", None
    return "deny", "off_list_write_" + trust, "write"


async def answer(host, tool, inp, cwd, *, receipt=None, settings_context=None, src=None, background=None,
                 fingerprint=None, state_subject, request_live=None, denial=None):
    """Resolve authority on-loop and recheck after off-loop inspection and audit."""
    import asyncio
    from . import claude_children, routine
    turn_agent = getattr(host, "agent", None)
    send = getattr(turn_agent, "cur_send", None)
    native = claude_children.request(host)
    from .failover import allowed_request
    from . import approval_level
    grant_id = approval_level.active_grant(host)
    from . import owner_schedule
    scheduled = owner_schedule.read(turn_agent, tool, inp)
    def live():
        return (state_subject.live(host) and allowed_request(host) and (native is None or native.live())
                and (not ordinary_source(src) or background is not None or
                     (getattr(host, "agent", None) is turn_agent and getattr(turn_agent, "cur_send", None) is send))
                and (not grant_id or (approval_level.active_grant(host) == grant_id
                     and (ordinary_source(src) or not approval_level.external_request(host, background=background))))
                and (request_live is None or request_live())
                and (not scheduled or owner_schedule.live(turn_agent, scheduled))
                and _dispatch_live(host, background)
                and (src.get("type") != "goal_step" or host.goals.steps.authorizes(turn_agent, send))
                and (not src.get("routine") or (routine.current(host) is not None and turn_agent.cur_send is send))
                and (src.get("verified_same_owner") is not True or _same_owner_live(src)))

    def changed():
        if isinstance(receipt, dict):
            receipt.update(reason='state_authority_changed', approval_card_shown=False)
        return {'behavior':'deny', 'reason':'state_authority_changed',
                'message':'Controller state changed; no operation confirmed.'}
    if not state_subject.live(host):
        return changed()
    src = src or source(host, settings_context=settings_context, background=background)
    if not live():
        return changed()
    if scheduled and src.get("type") == "host_system" and src.get("trust") == "host_read":
        src = dict(_make("scheduled_task", ("会话内", "in session"), "host_read"), scheduled_read=scheduled)
    grant = src.get("continuation")
    if not cwd:     # no host agent_cfg (e.g. a configured-later host): the running adapter's own working directory
        cwd = ((getattr(getattr(host, "agent", None), "cfg", None) or {}).get("dir")) or None
    from . import handoff
    own_cfg = None
    try:
        if (denial is None and not grant and "read_digest" not in src and not src.get("read_only") and src.get("trust") != "unknown" and src.get("type") not in ("avatar", "busy_dispatch") and handoff.owner_side(getattr(host, "agent", None))
                and not host.stopped()):
            own_cfg = host._switch_cfg()
    except Exception:  # noqa: BLE001 — no exemption, the ordinary decision below
        own_cfg = None
    own = own_cfg is not None and await asyncio.to_thread(
        lambda: handoff.own_read(tool, inp, own_cfg)
        or ((native is None or native.notice is None) and handoff.own_state(tool, inp, own_cfg)))
    if not live():
        return changed()
    # Preserve the first refusal across audit. A second path inspection could
    # see a changed file and skip the default confirmation entirely.
    if denial is not None:
        if denial[0] != "deny":
            return changed()
        decision, reason, key = denial
    elif own:
        decision, reason, key = "allow", "own_handoff", None
    else:
        decision, reason, key = await asyncio.to_thread(decide, host, tool, inp, cwd, src)
    if not live():
        return changed()
    if fingerprint and decision == "allow":
        reason = "fingerprint_headless"
    recorded = await asyncio.to_thread(_record, host, tool, inp, decision, reason, state_subject, src)
    if recorded is None or not live():
        return changed()
    rid, agent = recorded
    host.st.log("ask_done", id=rid, agent=agent, tool=tool, decision=decision, reason=reason,
                source_type=src["type"], trust=src["trust"], card=False, detail=audit_target(host, inp, src),
                **({"shape": log_shape(fingerprint)} if fingerprint else {}))
    from . import continuation
    if grant:
        continuation.decided(host, native, send, decision, (tool, inp, src.get("held")))
    elif decision == "deny" and continuation.owner_work(native, send):
        continuation.held(host, native, send, tool, inp, src.get("held"))
    if isinstance(receipt, dict):
        receipt.update(id=rid, reason=reason, approval_card_shown=False, source=src["type"])
    if not live():
        return changed()
    if decision == "allow":
        if (src.get("trust") == "owner" and src.get("type") in ("owner_remote", "owner_terminal", "owner_channel")
                and not grant and not fingerprint):
            await asyncio.to_thread(note_touched, host, tool, inp, cwd)
            if not live():
                return changed()
            if (native is None and tool == "Read" and getattr(turn_agent, "cur_send", None) is send
                    and type(roster := getattr(turn_agent, "claude_children", None)) is claude_children.Roster):
                from . import approval_review
                roster.read_allowed(approval_review.digest(inp))
        return {"behavior": "allow", "updatedInput": inp}
    zh, en = _REFUSALS[key]
    message = zh.format(**src) + " / " + en.format(**src)
    from . import provenance
    if key == "write" and src.get("type") == "host_system" and provenance.loop_refused(host):
        message += "\n" + provenance.LOOP[0] + " / " + provenance.LOOP[1]
    elif (key == "write" and src.get("type") == "host_system" and src.get("trust") == "host_read"
            and src.get("native_notice") is not True and not src.get("read_digest")):
        message = (f"这一轮来自「{src['label']}」。这项操作超出了该来源允许的范围。主机已拦下操作，没有弹出确认卡（不是主人拒绝）。"
                   f"只读核对可用 {host_turns.READ_HINT}。管道、&& 和 ; 的每一段都须只读，禁止写重定向和命令替换。"
                   f" / {src['label_en']}. The host blocked this operation without a card. Read-only checks include "
                   f"{host_turns.READ_HINT}. Each stage must be read-only. No output files or command substitution.")
    if key == "write" and src.get("type") in ("unknown", "host_system"):
        from . import claude_children
        message += claude_children.merged_note(host)
    from . import refusal_intent
    return {"behavior": "deny", "reason": reason, "message": message, **refusal_intent.outcome_fields(reason)}
