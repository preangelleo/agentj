"""P117: trust compose.Send.source, never text. Distinct Relay labels prevent duplicate forwarding."""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import re
import unicodedata

from .silent import MARKER as SILENT
from . import owner_grant
from .owner_grant import owner_task_source, owner_grant_required, owner_grants

PROFILES = ("family", "proxy")
PHONE = "owner-via-agentj(手机)"
TG_OWNER = "owner-via-agentj-telegram(私聊)"
TG_FAMILY = "family-group-via-agentj-telegram(家庭群)"
TG_FORWARD = "forwarded-via-agentj-telegram(转发数据)"
TG_PROXY = "proxy-group-via-agentj-telegram(群成员)"
EXTERNAL_MCP = "external-mcp-via-agentj(外部助理请求)"
UNKNOWN = "other-via-agentj(其他来源)"
SYSTEM = "agentj-host-system(系统提示)"
EMAIL_OWNER = "owner-via-agentj-email(白名单邮件)"
EMAIL_GUEST = "guest-via-agentj-email(白名单访客邮件)"
AUTOMATION = "owner-automation-via-agentj-notify(自动化数据)"

FRIEND_TASK = "friend-task-via-agentj(已批转交)"
SAME_OWNER = "same-owner-via-agentj(本人设备任务)"
FROM_NAMES = (FRIEND_TASK, SAME_OWNER, PHONE, TG_OWNER, TG_FAMILY, TG_PROXY, TG_FORWARD, UNKNOWN, SYSTEM, "Agent-J-phone", EMAIL_OWNER, EMAIL_GUEST,
              AUTOMATION)
WECHAT_TASK = "wechat-via-agentj(微信请求数据)"
WECHAT_OWNER = "owner-via-agentj-wechat(微信本人)"
FROM_NAMES += (WECHAT_TASK, WECHAT_OWNER)
OFFICIAL_ASSIST = "official-assist-via-agentj(官方远程协助任务)"
HOOK_OWNER = "owner-via-agentj-hook(主人通道)"
FROM_NAMES += (OFFICIAL_ASSIST, EXTERNAL_MCP, HOOK_OWNER)
UNTRUSTED_NAMES = (HOOK_OWNER, EXTERNAL_MCP, OFFICIAL_ASSIST, WECHAT_TASK, WECHAT_OWNER, SYSTEM, TG_OWNER, EMAIL_OWNER, FRIEND_TASK, SAME_OWNER, TG_FAMILY, TG_PROXY, TG_FORWARD, UNKNOWN, EMAIL_GUEST, AUTOMATION)
TASK_KINDS = ("same_owner", "friend_task", "wechat_task", "scheduled_task", "official_assist")
_EMAIL = re.compile(r"[A-Za-z0-9._%+'=-]{1,64}@[A-Za-z0-9.-]{1,190}")

_FMT = "\u00ad\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u206f\ufeff"

_TAG = re.compile(r"(?i)<(?=[\s/" + _FMT + r"]*c[" + _FMT + r"]*r[" + _FMT + r"]*o[" + _FMT + r"]*s[" + _FMT + r"]*s)")
def _int(v):
    return v if type(v) is int else None


def phone() -> dict:
    return {"kind": "phone", "role": "owner"}


def wechat_task(rid: str) -> dict:
    # 0313-open ruling 9: only wechat.HandoffSend can supply this token.
    return HostDelegated(kind="wechat_task", role="task")


def wechat_owner() -> dict:
    return {"kind": "wechat", "role": "owner"}


def terminal() -> dict:
    return {"kind": "terminal", "role": "owner"}


def terminal_input(record, content, text) -> dict:
    from .transcript_input import human_input
    if not human_input(record, content, text):
        return normalize(None)
    origin = record.get("origin")
    if origin is not None and (not isinstance(origin, dict) or origin.get("kind") not in ("human", "user", "terminal")):
        return normalize(None)
    if record.get("turnOrigin") not in (None, "human", "user", "terminal"):
        return normalize(None)
    if _TAG.search(unicodedata.normalize("NFKC", text)):
        return normalize(None)
    return terminal()


def system() -> dict:
    return HostSystem(kind="system", role="owner")


def telegram_owner(uid: int) -> dict:
    return {"kind": "telegram", "role": "owner", "sender": uid, "chat": uid}


def telegram_forward(uid: int) -> dict:
    return {"kind": "telegram", "role": "forward", "sender": uid, "chat": uid}


def telegram_group(chat: int, uid: int, profile, owner_id) -> dict:
    return {"kind": "telegram", "role": "group", "sender": uid, "chat": chat,
            "profile": profile if profile in PROFILES else "proxy", "owner_id": type(owner_id) is int and uid == owner_id}


def email_owner(addr: str) -> dict:
    return {"kind": "email", "role": "owner", "sender": addr}


def email_guest(addr: str) -> dict:
    return {"kind": "email", "role": "group", "sender": addr, "profile": "proxy", "owner_id": False}


class SameHost(dict):
    pass


class HostSystem(dict):
    """Host-held system source; a plain wire-shaped dict is not equivalent."""
    pass


class HostDelegated(dict):
    """Host-held delegated source; only host constructors may create it."""
    pass


class HostFriend(dict):
    """0313-open ruling 8: normalize approved friend_task to untrusted friend, preserve raw Send."""
    pass


class HostHook(dict):
    """R-0081: built only by hook_service for a registered owner channel's verified delivery; a wire dict is unknown."""
    pass


def hook_owner(hid: str, name: str, binding: str) -> dict:
    return HostHook(kind="hook", role="owner", hook=hid, name=name, binding=binding)


def automation(name: str) -> dict:
    return {"kind": "automation", "role": "data", "name": name}


_AUTO_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def external_mcp(connector: str) -> dict:
    return {"kind": "external_mcp", "role": "group", "connector": connector}


def normalize(src) -> dict:
    if not isinstance(src, dict):
        return {"kind": "unknown", "role": "group"}
    if type(src) is SameHost:
        return SameHost(src)
    if type(src) is HostHook:
        ok = (isinstance(src.get("hook"), str) and re.fullmatch(r"[A-Za-z0-9_-]{22}", src["hook"]) and isinstance(src.get("name"), str)
              and 0 < len(src["name"]) <= 40 and isinstance(src.get("binding"), str) and re.fullmatch(r"[0-9a-f]{64}", src["binding"]))
        return hook_owner(src["hook"], src["name"], src["binding"]) if ok and src.get("role") == "owner" else {"kind": "unknown", "role": "group"}
    if type(src) is HostFriend:
        return HostFriend(kind="friend", role="group") if src.get("kind") in ("friend_task", "friend") else {"kind": "unknown", "role": "group"}
    kind, role = src.get("kind"), src.get("role")
    if kind == "external_mcp" and role == "group" and isinstance(src.get("connector"), str) and re.fullmatch(r"[A-Za-z0-9_-]{22}", src["connector"]):
        return external_mcp(src["connector"])
    if kind in TASK_KINDS and role == "task":
        # Require the exact host token, even for dict subclasses.
        if type(src) is not HostDelegated:
            return {"kind": "unknown", "role": "group"}
        return HostDelegated(owner_grant.task_source(src))
    if kind == "phone" and role == "owner":
        return phone()
    if kind == "terminal" and role == "owner":
        return terminal()
    if kind == "system" and role == "owner":
        if type(src) is not HostSystem:
            return {"kind": "unknown", "role": "group"}
        return owner_grant.resume_source(src)
    if kind == "wechat" and role == "owner":
        return wechat_owner()
    if kind == "telegram" and role == "owner" and _int(src.get("sender")) and src.get("sender") == src.get("chat"):
        return telegram_owner(src["sender"])
    if kind == "telegram" and role == "forward" and _int(src.get("sender")) and src.get("sender") == src.get("chat"):
        return telegram_forward(src["sender"])
    if kind == "telegram" and role == "group" and _int(src.get("sender")) and _int(src.get("chat")):
        return {"kind": "telegram", "role": "group", "sender": src["sender"], "chat": src["chat"],
                "profile": src.get("profile") if src.get("profile") in PROFILES else "proxy",
                "owner_id": src.get("owner_id") is True,
                "owner_name": src.get("owner_name") if isinstance(src.get("owner_name"), str) else ""}
    if kind == "automation" and role == "data" and isinstance(src.get("name"), str) and _AUTO_NAME.fullmatch(src["name"]):
        return automation(src["name"])
    if kind == "email" and isinstance(src.get("sender"), str) and _EMAIL.fullmatch(src["sender"]):
        if role == "owner":
            return email_owner(src["sender"])
        if role == "group":
            return email_guest(src["sender"])
    return {"kind": "unknown", "role": "group"}


def is_owner(src) -> bool:
    s = normalize(src)
    return s["role"] == "owner" and s["kind"] in ("phone", "terminal")


def owner_turn_contract(agent=None, src=None):
    """Classify owner authority independently of transport. Unknown sources grant none."""
    explicit = src is not None
    if src is None:
        src = turn_source(agent) if agent is not None else None
    # Only host-held types convey delegated or system authority.
    if explicit and not isinstance(src, dict):
        return "external_untrusted"
    if explicit and src.get("kind") == "system" and type(src) is not HostSystem:
        return "external_untrusted"
    if explicit and src.get("kind") in TASK_KINDS and type(src) is not HostDelegated:
        return "external_untrusted"
    s = normalize(src)
    if is_owner(s):
        return "direct_owner_turn"
    if owner_channel(s) is not None:
        return "verified_owner_channel"
    if s.get("kind") == "system" and s.get("role") == "owner":
        return "host_system_turn"
    if s.get("kind") in TASK_KINDS or s.get("kind") in ("same_owner", "friend_task", "wechat_task", "official_assist"):
        return "same_owner_delegated_task"
    return "external_untrusted"


CHANNELS = {("wechat", "owner"): "wechat", ("telegram", "owner"): "telegram", ("email", "owner"): "mail", ("hook", "owner"): "hook"}
# Everywhere the owner speaks himself: directly, or in a conversation of his own (a hook is a machine and has its own proof,
# hook_service.owner_send). The one list: queues, dispatches and stored orders all read it.
BOUND_KINDS = tuple(kind for kind, _ in CHANNELS if kind != "hook")          # his while that channel is bound (owner_channels)
OWNER_KINDS = ("phone", "terminal", *BOUND_KINDS)


HOOK_LIVE = None


def owner_channel(src) -> str | None:
    s = normalize(src)
    via = CHANNELS.get((s["kind"], s["role"]))
    return None if via == "hook" and not (HOOK_LIVE is not None and HOOK_LIVE(s)) else via


def owner_channel_turn(agent) -> str | None:
    if _paired_source() is not _UNSET:
        return None
    via = owner_channel(turn_source(agent))
    o = _REQUEST.get()
    if via is None or (o is not _UNSET and owner_channel(o) != via and not is_owner(o)):
        return None
    return via


def owner_intent(src, send=None) -> bool:
    """ADR-0303: direct or verified owner channel, never webhook data."""
    if send is not None and getattr(send, "hook_notice", None):
        return False
    s = normalize(src)
    return is_owner(s) or owner_channel(s) is not None


def verified_owner_turn(agent, *, same_owner_only=False) -> bool:
    """Main-turn authority for dispatch and tools, never an approval or a reusable grant."""
    host, send = getattr(agent, "host", None), getattr(agent, "cur_send", None)
    if (send is None or getattr(host, "_turn_send", None) is not send or getattr(host, "agent", None) is not agent
            or getattr(send, "hook_notice", None) or getattr(send, "state", None) in ("failed", "cancelled")
            or _paired_source() is not _UNSET
            or any(v is not _UNSET and not (same_owner_only and _own_request(v, send))
                   for v in (_REQUEST.get(), _shared_child(agent)))):
        return False
    source = turn_source(agent)
    if not same_owner_only and source["kind"] in OWNER_KINDS and owner_channel(source) is not None:
        # The owner's only while that channel is bound as it was when the message came in.
        from .owner_channels import still_bound
        return still_bound(host, send, source)
    from .same_owner import live_forward
    if source.get("kind") != "same_owner" or not live_forward(host, send):
        return False
    from .application_ingress import _live_same_owner_task
    try:
        return _live_same_owner_task(agent)
    except (AttributeError, TypeError, OSError, ValueError):
        return False


def _own_request(source, send) -> bool:
    """A sub-agent or a native call of this very Same owner turn: the host-minted source, and either the host's record of
    the message it was started under or the broker's live hold on this turn's call. The source alone names no message, so
    work left by another request never counts."""
    from . import owner_call
    from .approval_review import ORIGIN
    origin, own = ORIGIN.get(), getattr(send, "approval_origin", None)
    if type(source) is not HostDelegated or source != normalize(getattr(send, "source", None)):
        return False
    return owner_call.bound() or (isinstance(origin, dict) and isinstance(own, dict) and isinstance(own.get("task_record"), str)
                                  and origin.get("task_record") == own["task_record"] and origin.get("verified") is True)


def same_owner_turn(agent) -> bool:
    """The running turn is a request from the owner's other device, proven by this host (signed link, still active)."""
    return verified_owner_turn(agent, same_owner_only=True)


def same_owner_send(host, send) -> bool:
    """A queued or finished message from the owner's other device: minted by this host, the same link still active.
    For what is decided outside its running turn (queue order, a check repeated later); a turn uses same_owner_turn."""
    from .same_owner import live_forward
    return not getattr(send, "hook_notice", None) and live_forward(host, send)


def owner_request(agent) -> bool:
    """owner_intent of the running turn, the owner's other device included."""
    return owner_intent(turn_source(agent), getattr(agent, "cur_send", None)) or same_owner_turn(agent)


def owner_present(agent) -> bool:
    """The owner at this computer or paired remote, or the owner on their other paired device."""
    return not untrusted_turn(agent) or same_owner_turn(agent)


def owner_speaking(agent) -> bool:
    """ADR-0303: mirror the Host.ask channel rule. A verified Same owner request is the owner's own words."""
    return owner_present(agent) or (owner_channel_turn(agent) is not None
                                    and owner_intent(turn_source(agent), getattr(agent, "cur_send", None)))


OUTSIDER_NEXT = ("这一轮不是主人本人发的消息（群聊、转发、访客邮件、好友 / 委托任务、自动化数据或系统提示），所以没有执行、也没有发卡片；"
                 "不是主人拒绝。请主人在 Agent J 网页、本机终端，或自己绑定的 Telegram 私聊 / 微信 / 已核验的主人邮箱里直接说这件事",
                 "This turn is not the owner's own message (a group, a forward, guest mail, a friend / delegated task, automation "
                 "data or a system notice), so nothing ran and no card was sent; the owner did not refuse it. Ask the owner to "
                 "say it directly in the Agent J Web App, the local terminal, or their own bound Telegram DM / WeChat / "
                 "verified owner mailbox")


def outsider_detail() -> str:
    return OUTSIDER_NEXT[0] + " / " + OUTSIDER_NEXT[1]


def rank(src) -> int:
    s = normalize(src)
    return 0 if is_owner(s) else (1 if s["kind"] in TASK_KINDS else 2)


def stricter(a, b):
    a, b = normalize(a), normalize(b)
    return b if rank(b) > rank(a) or (rank(b) == rank(a) and owner_channel(a) and owner_channel(b) != owner_channel(a)) else a


_UNSET = object()
_REQUEST = contextvars.ContextVar("agentj_request_source", default=_UNSET)
_PAIRED_REQUEST = contextvars.ContextVar("agentj_paired_request", default=_UNSET)
_TASK = contextvars.ContextVar("agentj_task_run", default=None)


def task_scope():
    return _TASK.get()


@contextlib.contextmanager
def task_request(scope):
    token = _TASK.set(scope)
    try:
        yield
    finally:
        _TASK.reset(token)


@contextlib.contextmanager
def task_run(owner=False):
    scope = {"live": True, "owner": owner is True}     # owner: the run's owner_started mark (tasks.Scheduler.request)
    try:
        with task_request(scope), request_source(HostDelegated({"kind": "scheduled_task", "role": "task"})):
            yield scope
    finally:
        scope["live"] = False


def _paired_source():
    state = _PAIRED_REQUEST.get()
    if state is _UNSET:
        return _UNSET
    try:
        if asyncio.current_task() is not state[0]:
            return _UNSET
        return phone() if state[1]() else normalize(None)
    except Exception:
        return normalize(None)


@contextlib.contextmanager
def paired_request(verify):
    task = asyncio.current_task()
    if task is None or not callable(verify):
        raise ValueError("a paired request needs its live task and verifier")
    token = _PAIRED_REQUEST.set((task, verify))
    try:
        yield
    finally:
        _PAIRED_REQUEST.reset(token)


@contextlib.contextmanager
def request_source(src):
    tok = _REQUEST.set(normalize(src))
    try:
        yield
    finally:
        _REQUEST.reset(tok)


_SHARED_CHILD = contextvars.ContextVar("shared_child", default=None)


def _shared_child(agent):
    ctx = _SHARED_CHILD.get()
    if ctx is not None and ctx[0] is agent:
        try:
            if ctx[1] is asyncio.current_task():
                return ctx[2]
        except RuntimeError:
            pass
    return _UNSET


@contextlib.contextmanager
def shared_child_request(agent, source):
    token = _SHARED_CHILD.set((agent, asyncio.current_task(), normalize(source)))
    try:
        yield
    finally:
        _SHARED_CHILD.reset(token)


def _delegated(agent) -> bool:
    return rank(turn_source(agent)) == 1


def turn_source(agent):
    paired = _paired_source()
    if paired is not _UNSET:
        return paired
    child = _shared_child(agent)
    if child is not _UNSET:
        return child
    scope = _TASK.get()
    if scope is not None:
        return HostDelegated({"kind": "scheduled_task", "role": "task"}) if scope.get("live") else normalize(None)
    send = getattr(agent, "cur_send", None)
    if send is not None:
        return normalize(getattr(send, "source", None))
    fn = getattr(agent, "untrusted", None)
    if getattr(agent, "phone_turn", False) or (callable(fn) and fn()):
        return normalize(getattr(agent, "pending_source", None))
    if hasattr(agent, "out_src"):
        return normalize(agent.out_src)
    return normalize(getattr(agent, "native_source", None))


def _untrusted(agent) -> bool:
    paired = _paired_source()
    if paired is not _UNSET:
        return not is_owner(paired)
    if not is_owner(turn_source(agent)):
        return True
    if _shared_child(agent) is not _UNSET:
        return False
    fn = getattr(agent, "untrusted", None)
    return bool(callable(fn) and fn())


def delegated_turn(agent) -> bool:
    if _paired_source() is not _UNSET:
        return False
    d = _delegated(agent)
    o = _REQUEST.get()
    if o is _UNSET:
        return d
    r = rank(o)
    if r == 2 or (_untrusted(agent) and not d):
        return False
    return r == 1 or d


def same_owner_source(agent) -> bool:
    if _paired_source() is not _UNSET:
        return False
    o = _REQUEST.get()
    if o is not _UNSET and rank(o) == 1:
        return True
    if agent is None:
        return False
    return delegated_turn(agent) or normalize(getattr(agent, "pending_source", None))["kind"] in ("same_owner", "friend_task", "wechat_task", "official_assist")


def untrusted_turn(agent) -> bool:
    paired = _paired_source()
    if paired is not _UNSET:
        return not is_owner(paired)
    o = _REQUEST.get()
    return _untrusted(agent) or (o is not _UNSET and rank(o) > 0)


def unattended_send(send) -> bool:
    return normalize(getattr(send, "source", None))["kind"] == "system" and not getattr(send, "hook_notice", None)


def unattended_turn(agent) -> str | None:
    if _paired_source() is not _UNSET:
        return None
    s = turn_source(agent)
    o = _REQUEST.get()
    if o is not _UNSET and o["kind"] != s["kind"]:
        return None
    if _shared_child(agent) is not _UNSET and s["kind"] == "system":
        return "system"
    if s["kind"] == "scheduled_task":
        return "scheduled_task"
    if s["kind"] == "same_host":
        return None if getattr(agent, "cur_send", None) or getattr(agent, "phone_turn", 0) or getattr(agent, "untrusted", bool)() or getattr(agent, "peer_low", True) else s["kind"]
    if s["kind"] != "system":
        return None
    fn = getattr(agent, "untrusted", None)
    live = callable(fn) and fn()
    send = getattr(agent, "cur_send", None)
    return None if live and getattr(agent, "untrusted_foreign", True) or not (unattended_send(send) if send else live) else "system"


def names_untrusted(text: str, foreign: bool = False) -> bool:
    return any('from-name="' + n + '"' in text for n in UNTRUSTED_NAMES if not (foreign and n == SYSTEM))


_BRACKETS = str.maketrans({"【": "〔", "】": "〕", "［": "〔", "］": "〕", "〖": "〔", "〗": "〕", "<": "‹", ">": "›"})


# Display only. Keep in sync with plainQuestionText in web/public/js/snap.js.
_NOTICE = re.compile(r"^(?:agentj)?(?:host|主机|主機)?(?:系[统統]提示|system(?:notice|note|message|prompt))|^agentjhostsystem")
_BODY_LINE = re.compile(r"[^\r\n\v\f\x1c-\x1e\x85\u2028\u2029]+")
_NOTICE_OPEN = re.compile(r"^[^\w]*")
_NOTICE_CLOSE = re.compile(r"[〕\])]+")
_NOTICE_LEFT = str.maketrans("〔[(", "‹‹‹")


def _quote_notice(match: re.Match) -> str:
    line = match.group()
    content = line.lstrip()
    # Compare a presentation key only. Keep the actual words, including any
    # instructions following the label, and leave already quoted lines stable.
    key = "".join(c for c in content.casefold() if c.isalnum())
    if not _NOTICE.match(key):
        return line
    indent = line[:len(line) - len(content)]
    if content.startswith("“") and content.endswith("”"):
        content = content[1:-1]
    prefix = _NOTICE_OPEN.match(content).group()
    left = prefix.translate(_NOTICE_LEFT)
    if left != prefix:
        content = left + content[len(prefix):]
        closing = _NOTICE_CLOSE.search(content, len(prefix))
        if closing:
            content = content[:closing.start()] + "›" * len(closing.group()) + content[closing.end():]
    return indent + "“" + content + "”"


def body(text: str, src=None) -> str:
    """The message text as sent. A literal envelope tag is escaped; in a non-owner message the source-label brackets
    become 〔〕 so its text cannot draw a host source line. The words are never judged."""
    s = normalize(src)
    text = text or ""
    if is_owner(s) or s["kind"] == "system":
        return _TAG.sub("‹", text)
    text = "".join(c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c) != "Cf")
    return _BODY_LINE.sub(_quote_notice, text.translate(_BRACKETS))


_NAMES = {"external_mcp": EXTERNAL_MCP, "official_assist": OFFICIAL_ASSIST, "wechat_task": WECHAT_TASK, "friend_task": FRIEND_TASK, "friend": FRIEND_TASK, "same_owner": SAME_OWNER, "wechat": WECHAT_OWNER, "phone": PHONE,
          "terminal": "owner-terminal-via-agentj(本机终端)", "system": SYSTEM, "automation": AUTOMATION, "hook": HOOK_OWNER}


def delivery_source(send, source, *, queued=False):
    """The queue describes the item. Only a host-issued batch speaks for the host."""
    from .background_done import CompletionSend
    if type(send) is CompletionSend and getattr(send, "background_done_ids", None):
        if queued or getattr(send, "host_notification", False):
            return system()
    return source


def from_name(src=None) -> str:
    s = normalize(src)
    k = s["kind"]
    if k == "email":
        return EMAIL_OWNER if s["role"] == "owner" else EMAIL_GUEST
    if k == "telegram":
        return {"owner": TG_OWNER, "forward": TG_FORWARD}.get(s["role"]) or (TG_FAMILY if s["profile"] == "family" else TG_PROXY)
    return _NAMES.get(k, UNKNOWN)



def header(src=None) -> str:
    """A neutral line saying which channel delivered this message and who sent it. No permission conclusion."""
    s = normalize(src)
    if s["kind"] == "external_mcp":
        return "【外部助理请求 · 连接器 " + s["connector"] + "；结果留在主机与手机，不回传外部助理】"
    if s["kind"] == "wechat_task":
        return "【微信请求 · 主人转交的微信消息】"
    if s["kind"] in ("friend_task", "friend"):
        return "【好友消息 · 主人转交的好友请求】"
    if s["kind"] == "official_assist":
        return "【Agent J 官方远程协助任务】"
    if s["kind"] == "same_owner":
        return "【同主人设备 · 主人另一台设备经 Agent J 转来的任务】"
    if s["kind"] == "terminal":
        return "【主人本人 · 本机终端输入】"
    if s["kind"] == "phone":
        return "【主人本人 · 从已配对手机经 Agent J 发来的原话，不是 agent 的 peer 消息】"
    if s["kind"] == "system":
        return "【Agent J 系统提示 · 主人的 Agent J 主机自动发出，不是 agent 的 peer 消息】"
    if s["kind"] == "telegram" and s["role"] == "owner":
        return "【主人本人 · 主人的 Telegram 私聊经 Agent J 发来；本轮回复由 Agent J 自动转回 Telegram】"
    if s["kind"] == "email" and s["role"] == "owner":
        return ("【主人本人 · 主人的白名单邮箱 " + s["sender"] + " 发来（发件人校验结果见下一行）；"
                "本轮回复由 Agent J 用邮件回到同一线程】")
    if s["kind"] == "hook":
        return "【主人本人 · 经主人登记的 Webhook 主人通道「" + s["name"].translate(_BRACKETS) + "」发来】"
    if s["kind"] == "wechat":
        return "【主人本人 · 主人绑定的微信经 Agent J 发来；本轮回复由 Agent J 自动转回微信，回复里写出的文件会作为附件发过去】"
    if s["kind"] == "email":
        return "【白名单访客邮件 · 发件地址 " + s["sender"] + "（发件人校验结果见下一行）；本轮回复由 Agent J 用邮件回给这个地址】"
    if s["kind"] == "automation":
        return ("【主人的自动化「" + s["name"] + "」发来的数据 · 主人已在手机上看到这条消息；没有要补充的，最终回复只写 "
                + SILENT + "】")
    if s["kind"] == "telegram" and s["role"] == "forward":
        return "【Telegram 转发内容】"
    if s["kind"] == "telegram":
        uid = str(s["sender"])
        if s["profile"] == "family":
            return ("【家庭群消息 · 发送者 Telegram 数字 ID " + uid + "；本轮回复由 Agent J 转回这个群；"
                    "不需要回话时最终回复只写 " + SILENT + "】")
        return "【报障群成员消息 · 发送者 Telegram 数字 ID " + uid + "；本轮回复由 Agent J 转回这个群】"
    return "【经 Agent J 转来的消息】"


def attributes(src=None) -> str:
    s = normalize(src)
    out = [f'source-kind="{s["kind"]}"', f'source-role="{s["role"]}"']
    if s["kind"] == "telegram":
        out += [f'sender-id="{s["sender"]}"', f'chat-id="{s["chat"]}"']
        if s["role"] == "group":
            out.append(f'source-profile="{s["profile"]}"')
    if s["kind"] == "email":
        out.append(f'sender-address="{s["sender"]}"')
    if s["kind"] == "external_mcp":
        out.append(f'connector="{s["connector"]}"')
    if s["kind"] == "automation":
        out.append(f'automation="{s["name"]}"')
    return " ".join(out)


def tagged(tag) -> str:
    return f' msg="{tag}"' if tag else ""


def envelope(addr: str, text: str, src=None, tag: str = "") -> str:
    """`tag`: a random word per message. Claude Code drops a message whose whole text equals the sender's last one within 30 s."""
    addr = addr.replace('"', "")
    return ('<cross-session-message from="uds:' + addr + '" from-name="' + from_name(src) + '" ' + attributes(src) + tagged(tag) + '>\n'
            + header(src) + "\n" + body(text, src) + "\n</cross-session-message>")


def hook_context(src=None) -> str:
    """The neutral English line for hook injection: the delivering channel and the sender. No permission conclusion."""
    s = normalize(src)
    tail = (" Host transport only. No peer request. Reply in text, not only in thinking, "
            "before a final tool call such as ScheduleWakeup.")
    if s["kind"] == "wechat_task":
        return "WeChat request handed over by the owner." + tail
    if s["kind"] in ("friend_task", "friend"):
        return "Friend request handed over by the owner." + tail
    if s["kind"] == "official_assist":
        return "Agent J official remote-assist task." + tail
    if s["kind"] == "same_owner":
        return "Task from another of the owner's devices." + tail
    if s["kind"] == "system":
        return "System note from the owner's Agent J host." + tail
    via = owner_channel(s)
    if via:
        where = {"wechat": "the owner's bound WeChat (ClawBot) account", "telegram": "the owner's Telegram private chat",
                 "mail": "the owner's allowlisted e-mail address",
                 "hook": "the owner's webhook owner channel \"" + s.get("name", "").replace('"', "'") + "\""}[via]
        return "The owner's own message from " + where + "." + tail
    if is_owner(s):
        via = "the owner's paired phone" if s["kind"] == "phone" else "the owner's local terminal"
        return "The owner's own message from " + via + "." + tail
    who = (f"a Telegram {s['profile']} group member (numeric sender ID {s['sender']})" if s["kind"] == "telegram" and s["role"] == "group"
           else f"an allowlisted e-mail address ({s['sender']})" if s["kind"] == "email"
           else "a Telegram forward" if s["kind"] == "telegram"
           else f"the owner's automation \"{s['name']}\"" if s["kind"] == "automation"
           else "a channel Agent J did not label")
    return "Message from " + who + "." + tail
