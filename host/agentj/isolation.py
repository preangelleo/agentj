"""Host-owned setting and receipt for the main harness filesystem fence."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets
import stat

from . import preferences

KEY = "agent.isolation"
ACTION = "isolation_set"
MIGRATION = "202611300386"
INIT_HINT = (
    "主 Agent 默认以本机账号和 AI 工具允许的完整权限运行，可在「设置 → 安全 → 在隔离环境中运行」开启隔离。 / "
    "By default, your main Agent runs with the full permissions allowed by your local account and AI tool, "
    "and you can enable isolation in Settings → Safety → Run in an isolated environment."
)


def choice_path(st):
    return st.root / "runtime/isolation-choice.json"


def choice(st) -> dict | None:
    try:
        fd = os.open(choice_path(st), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 4096):
                return None
            obj = json.loads(os.read(fd, 4096))
        finally:
            os.close(fd)
        if isinstance(obj, dict) and type(obj.get("value")) is bool and isinstance(obj.get("generation"), str):
            return obj
    except (OSError, ValueError, AttributeError, TypeError):   # incl. a state object without a usable folder (callers' stand-ins)
        pass
    return None


def record(value: bool, *, conflict=False, fresh=False, strict=False) -> dict:
    return {"value": value, "generation": secrets.token_hex(16), "conflict": conflict, "fresh": fresh, "strict": strict}


def _installed_state(st, doc):
    installed = st.exists() or st.config_path.exists()
    cfg = st.config() if installed else {}
    chosen = preferences.get(doc, KEY)
    if not installed or cfg.get("isolation_default") is False:
        return chosen is True, False, chosen is None
    legacy = (cfg.get("agent") or {}).get("fence")
    # 0.31.0 ran fenced unless either source said off, and wrote `fence: true` for every configured Agent: only the
    # old `--unfenced` flag is an owner's choice there. A conflict = an explicit on beside that flag, nothing else.
    return chosen if type(chosen) is bool else legacy is not False, chosen is True and legacy is False, False


def install_choice(st, doc=None) -> dict:
    """Derive an initial setting from new identity creation or pre-0.30.86 state."""
    value, conflict, fresh = _installed_state(st, doc)
    return record(value, conflict=conflict, fresh=fresh)


def selected(st, doc=None) -> bool:
    stored = choice(st)
    if stored is not None:
        return stored["value"]
    # A missing/corrupt committed record never re-reads an untrusted override
    # or applies the new-install default. Before migration, honour legacy state.
    try:
        if choice_path(st).exists() or (st.root / "config-migrations" / (MIGRATION + ".json")).exists():
            return True
        return _installed_state(st, doc)[0]
    except (OSError, ValueError, AttributeError, TypeError):    # nothing readable to decide from → on
        return True


def reconcile(st, doc=None) -> bool:
    """0311 (F1): an older version writes this key into the owner's file only. At serve start an explicit on there
    beside a recorded off becomes a recorded on, marked as a conflict; the reverse never switches isolation off.
    → True when isolation has to be on. The file is only decoded (N2): one invalid value elsewhere in it, or a record
    that cannot be rewritten, still leaves this start isolated."""
    stored = choice(st)
    if stored is None or stored["value"] is not False:
        return False
    try:
        if doc is None:
            doc = preferences.decode(preferences.path().read_text())
        if preferences.get(doc, KEY) is not True:
            return False
    except (OSError, ValueError, TypeError, AttributeError):
        return False
    try:
        from .state import _write_private
        _write_private(choice_path(st), json.dumps(record(True, conflict=True)).encode())
    except OSError:
        pass
    st.log("isolation_reconciled", fence=True, result="recorded" if (choice(st) or {}).get("value") is True else "not_recorded")
    return True


def with_choice(st, validated: dict, raw_doc=None) -> dict:
    preferences.put(validated, KEY, selected(st, raw_doc))
    return validated


def proposed(parsed: dict, current: dict) -> dict:
    """Preserve the host's setting when an unrelated operation omits it."""
    candidate = preferences.validate(parsed)
    if preferences.get(parsed, KEY) is None:
        preferences.put(candidate, KEY, preferences.get(current, KEY))
    return candidate


def managed(host) -> bool:
    cfg = host.agent_cfg or {}
    agent = host.agent
    # A shared OpenCode server without an external port is spawned and
    # managed here, including before the first spawn identifies its owner.
    if cfg.get("kind") == "opencode" and not cfg.get("shared_opencode_port"):
        return True
    owns = getattr(agent, "owns_harness", None)     # 0311: no Agent object, or one with no answer → what is configured
    return owns() if callable(owns) else cfg.get("session_mode") != "shared"


def active_process(agent):
    adapter_process = getattr(type(agent), "isolation_process", None)
    return adapter_process(agent) if adapter_process is not None else getattr(agent, "proc", None)


def state(host) -> dict:
    target = preferences.get(host.preferences, KEY, True)
    stored = choice(host.st) or {}
    epoch = getattr(host, "isolation_epoch", "")
    rev = hashlib.sha256(json.dumps([host.channel, epoch, stored.get("generation"), host.preferences],
                                   sort_keys=True).encode()).hexdigest()
    agent = host.agent
    external = not managed(host)
    proc = active_process(agent)
    effective = getattr(agent, "isolation_effective", None)
    if (external or proc is None or proc.returncode is not None or type(effective) is not bool
            or agent.is_down() or not agent.session_open()):
        effective = None
    if external:
        status = "shared"
    elif effective is target and not getattr(agent, "restart_pending", False):
        status = "applied"
    elif getattr(agent, "isolation_override", False) and effective is False and not getattr(agent, "restart_pending", False):
        status = "override"                 # 0311 (F6): this launch runs without the fence on the owner's one-launch approval
    elif getattr(agent, "isolation_paused", False) or (agent is not None and target and stored.get("strict")
                                                       and agent.is_down() and not getattr(agent, "restart_pending", False)):
        status = "paused"
    else:
        status = "next_message"
    return {"target": target, "effective": effective, "status": status, "revision": rev,
            "conflict": stored.get("conflict") is True, "fresh": stored.get("fresh") is True}


def receipt(view: dict, lang: str) -> str:
    en = lang == "en"
    return {
        # 0311 (F5): the status is the main Agent's process; tasks it started earlier run on under their own launch
        "applied": ("Isolation setting applied to the main Agent. Background tasks already running keep the setting they started with."
                    if en else "隔离设置已对主 Agent 生效；已在运行的后台任务沿用启动时的设置。"),
        "next_message": "Isolation setting saved. It takes effect from the next message." if en else "隔离设置已保存，下一条消息起生效。",
        "shared": "Isolation setting saved. It applies to sessions started by Agent J." if en else "隔离设置已保存，在 Agent J 启动的会话中生效。",
        "paused": "Isolation could not take effect. The Agent is paused." if en else "隔离未生效，Agent 已暂停。",
        "override": ("Isolation is not in effect. This run is not isolated, as you confirmed."
                     if en else "隔离未生效，本次按你的确认不隔离运行。"),
    }[view["status"]]


async def on_phone(host, session, obj) -> None:
    import re
    from . import controls, passkey, wire

    rid, target, nonce = obj.get("r"), obj.get("target"), obj.get("n")
    if not wire.is_rid(rid) or not host._paired_live(session):
        return

    async def refuse(why, **fields):
        controls.log(host.st, action=ACTION, device=session.device, result="refused:" + why)
        await host._ctl_res(session, rid, ACTION, False, why=why, **fields)

    if (not isinstance(target, dict) or set(target) != {"value", "revision"} or type(target["value"]) is not bool
            or not isinstance(target["revision"], str) or not re.fullmatch("[0-9a-f]{64}", target["revision"])
            or not isinstance(nonce, str) or not re.fullmatch("[0-9a-f]{32}", nonce)):
        return await refuse("shape")
    before = state(host)
    if target["revision"] != before["revision"]:
        return await refuse("changed", isolation=before)
    if host.stopped():
        return await refuse("estop")
    pk = host.st.passkey_of_device(session.device)
    if not pk:
        return await refuse("no_passkey")
    digest = controls.object_digest(ACTION, target)
    challenge = passkey.elevate_challenge(host.channel, session.device, nonce, ACTION, nonce, digest)
    if obj.get("fa") is None:
        if why := controls.check(host.st, controls.Nonces(), host.channel, session.device, obj, ACTION, target):
            return await refuse(why)
        return await host._ctl_res(session, rid, ACTION, False, why="passkey_required", fa=pk["id"],
                                   fa_s=passkey.pk_state(pk), fa_ch=wire.b64u(challenge))

    def authorize():
        if host.stopped():
            return "estop"
        if not host._paired_live(session):
            return "unbound"
        current = host.st.passkey_of_device(session.device)
        if current != pk:
            return "changed"
        if target["revision"] != state(host)["revision"]:
            return "changed"
        sig_key = host.st.sign_key(session.device)
        session_key = getattr(session, "sign_pub", None)
        if session_key and session_key != sig_key:
            return "changed"
        if why := controls.check(host.st, host.nonces, host.channel, session.device, obj, ACTION, target):
            return why
        if why := host.owner_uv_check(session, (current, challenge), obj):
            return why
        if not host._paired_live(session):
            return "unbound"
        latest = host.st.passkey_of_device(session.device) or {}
        if (host.st.sign_key(session.device) != sig_key
                or any(latest.get(key) != current.get(key) for key in ("id", "alg", "spki", "rp"))):
            return "changed"
        controls.log(host.st, action=ACTION, device=session.device, result="verified", obj=target,
                     sig=obj["sig"], n=nonce, ts=obj["ts"], extra={"passkey": "uv", "from": before["target"],
                                                                "to": target["value"], "revision": target["revision"]})
        return None

    result = await host.set_pref(KEY, target["value"], isolation_authorized=authorize)
    if not result.get("ok"):
        return await refuse(result.get("why") or "rejected", isolation=state(host))
    view = result["isolation"]
    controls.log(host.st, action=ACTION, device=session.device, result="ok", obj=target,
                 sig=obj["sig"], n=nonce, ts=obj["ts"], extra={"passkey": "uv", "from": before["target"],
                                                            "to": view["target"], "activation": view["status"]})
    await host._ctl_res(session, rid, ACTION, True, isolation=view)


def legacy_flag(st) -> None:
    """Apply the legacy CLI spelling through the ordinary preference transaction."""
    import fcntl

    fd = os.open(st.root / "preferences.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        raw, doc = preferences.read()
        if selected(st, doc):
            preferences.transact(st, preferences.edit(raw, KEY, False))
    finally:
        os.close(fd)
