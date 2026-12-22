
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import ctypes
from dataclasses import dataclass
import hashlib
import json
import os
import pathlib
import re
import secrets
import selectors
import threading
import shlex
import shutil
import socket
import struct
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import weakref

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import browser_authority, diskq, login_cli, passkey, provenance, wire

SIG_CONTEXT = "agentjarvis-elevate-v1"
SEAL_CONTEXT = "agentjarvis-seal-v1"
KINDS = ("sudo", "secret", "login")
KINDS += ("vshare",)
TTL = {"sudo": 120, "secret": 600, "login": 120, "vshare": 120}
TRIES = 3
LOCK_AFTER = 3
LOCK_BASE, LOCK_MAX = 60, 3600
TS_SKEW_MS = 120_000
MAX_OPEN = 4
MAX_VALUE = 8192
MAX_OUT = 256 * 1024
PROMPT_WAIT = 5.0
MAX_FRAME = 2 * 1024 * 1024
CMD_TIMEOUT, CMD_TIMEOUT_MAX = 600, 3600
SOCK_NAME = "elevate.sock"
ENV = "AGENTJ_ELEVATE_SOCK"
def refused_word(why: str) -> str:

    if why.startswith("passkey"):
        return "passkey"
    if why == "unverified_trigger":
        return "context"
    return why if why in ("late", "stale", "replay", "bad_signature", "no_key") else "shape"


PHONE_TYPES = ("elev_answer", "secret_out_open", "secret_out_decline")
PHONE_TYPES += ("elev_revoke",)
PHONE_TYPES += ("elev_stop", "elev_watch")
PHONE_TYPES += ("login_qr_check", "login_qr_cancel", "login_qr_tg", "login_qr_refresh", "login_qr_shown")
PHONE_TYPES += ("help_done", "help_text", "help_cancel")
PHONE_TYPES += ("ct_list", "ct_save", "ct_card_answer", "mail_fwd")
PHONE_TYPES += ("ct_rm", "ct_export", "ct_import")
PHONE_TYPES += browser_authority.PHONE_TYPES
RESULTS_NAME = "secret-results.json"
RESULTS_KEEP = 100



REQUEST_WAIT = 100
SECRET_SOURCE_DETAIL = ("无法核实此命令属于主人当前回合，未发送密钥卡 / "
                        "Agent J could not verify that this command belongs to the owner's current turn, so no secret card was sent")
MAX_SECRET_KEYS = 8
NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}")
_ID = re.compile(r"[0-9a-f]{32}")



def external_support(host, op, req=None) -> bool:
    """support / feedback_send refused as "external data": an OTG grant turn, or a turn that is not the owner's own
    (#0303 R1: the owner's Telegram DM / WeChat / verified mailbox count as the owner) unless signed Full access."""
    from . import approval_level, provenance
    agent = getattr(host, "agent", None)
    step = {"support": "agentj support", "feedback_send": "agentj feedback"}.get(op)   # 0304 A2-②: grant gate = UV steps only
    need = (provenance.owner_grant_required(agent, step, {k: v for k, v in req.items() if k != "t"})
            if isinstance(req, dict) else provenance.owner_grant_required(agent))
    return step is not None and (need or (not provenance.owner_speaking(agent) and not approval_level.autonomous(host)))


def _secret_source_result(agent, chat_proof, fallback_proof):
    """Add retry diagnostics only when an existing proof recorded background overlap."""
    result = {"result": "refused", "why": "secret_source", "detail": SECRET_SOURCE_DETAIL}
    overlap = "background_nonowner_overlap"
    if overlap not in (chat_proof, fallback_proof):
        return result
    tasks = getattr(agent, "bg_live", {})
    kinds = tuple(tasks.values()) if isinstance(tasks, dict) else ()
    result.update(
        reason_code=overlap,
        blocking_tasks=[
            f"{label} {i + 1}" for kind, label in (("shell", "Background command"), ("subagent", "Sub-agent"))
            for i in range(min(8, kinds.count(kind)))
        ],
        retry_after="background_tasks_end_and_owner_turn",
    )
    return result


class Refused(Exception):

    def __init__(self, why: str, detail: str = ""):
        super().__init__(why)
        self.why, self.detail = why, detail



def wipe(buf) -> None:

    if isinstance(buf, bytearray):
        for i in range(len(buf)):
            buf[i] = 0
    elif isinstance(buf, bytes) and len(buf) > 1:
        with contextlib.suppress(Exception):
            ctypes.memset(id(buf) + sys.getsizeof(buf) - len(buf) - 1, 0, len(buf))



def _h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def shown_fields(card: dict) -> list[str]:

    if card["kind"] == "sudo":
        fields = [card["cmd"], card["why"], card.get("effect") or ""]
    elif card["kind"] == "login":
        fields = [card["term"]]
    elif card["kind"] == "vshare":
        fields = [card["dev"], card["cred"], str(card["paired"]), ",".join(card["flags"])]
    else:
        fields = [card["name"], card["purpose"], card["dest"], card.get("verify") or ""]
    if card.get("auth") and card['kind'] not in ('sudo', 'login', 'vshare'):
        a = card["auth"]
        fields += [str(a.get(k, "")) for k in ("kind", "url", "code", "expires_at", "round", "rounds")]
    return fields + ([card['envelope_sha256']] if card.get('envelope_sha256') else [])


def shown_digest(kind: str, fields: list[str]) -> str:

    if kind not in KINDS:
        raise ValueError("bad kind")
    return _h("\n".join([SIG_CONTEXT, kind] + [_h(f) for f in fields]))


def signed_message(channel: str, device: str, rid: str, kind: str, decision: str, nonce: str, ts: int, digest: str,
                   ct_sha: str | None, grant: str | None = None, save: str | None = None) -> bytes:

    if decision not in ("allow", "deny") or kind not in KINDS:
        raise ValueError("bad decision")
    tail = ["grant:" + grant] if grant else []
    if save:
        tail.append("save:" + save)
    return "\n".join([SIG_CONTEXT, channel, device, rid, kind, decision, nonce, str(ts), digest, ct_sha or "-"] + tail).encode()


def seal_aad(channel: str, device: str, rid: str, kind: str, nonce: str, digest: str) -> bytes:
    return "\n".join([SEAL_CONTEXT, channel, device, rid, kind, nonce, digest]).encode()


def _raw_pub(priv: X25519PrivateKey) -> bytes:
    return priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def _key(shared: bytes, host_epk: bytes, phone_epk: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=host_epk + phone_epk, info=SEAL_CONTEXT.encode()).derive(shared)


def seal(host_epk: bytes, plaintext: bytes, aad: bytes) -> tuple[bytes, bytes]:

    e = X25519PrivateKey.generate()
    epk = _raw_pub(e)
    k = _key(e.exchange(X25519PublicKey.from_public_bytes(host_epk)), host_epk, epk)
    iv = os.urandom(12)
    return epk, iv + AESGCM(k).encrypt(iv, plaintext, aad)


def open_sealed(host_priv: X25519PrivateKey, phone_epk: bytes, blob: bytes, aad: bytes) -> bytearray:

    if len(phone_epk) != 32 or len(blob) < 12 + 16 + 1 or len(blob) > 12 + 16 + MAX_VALUE:
        raise ValueError("shape")
    host_epk = _raw_pub(host_priv)
    try:
        shared = host_priv.exchange(X25519PublicKey.from_public_bytes(phone_epk))
        k = _key(shared, host_epk, phone_epk)
        pt = AESGCM(k).decrypt(blob[:12], blob[12:], aad)
    except (InvalidTag, ValueError) as e:
        raise ValueError("seal") from e
    out = bytearray(pt)
    wipe(pt)
    return out



def _text(v, limit: int, *, required: bool, field: str) -> str:
    if v is None or v == "":
        if required:
            raise Refused("shape", f"{field} is required")
        return ""
    if not isinstance(v, str) or wire.text_problem(v, limit):
        raise Refused("shape", f"{field}: text up to {limit} characters, no control characters")
    return v


def interpreter_command(argv: list[str]) -> bool:
    from .elevate_helper import RULES
    reals = {os.path.realpath(argv[0])}
    if "/" not in argv[0]:
        reals |= {h for h in (RULES["resolve"](argv[0]), shutil.which(argv[0])) if h}
        reals |= {os.path.realpath(h) for h in reals}
    return RULES["password_needed"](argv, reals)


def helper_runnable(argv: list[str]) -> bool:
    from .elevate_helper import RULES
    real = RULES["resolve"](argv[0])
    return bool(real) and RULES["root_safe"](real) and not interpreter_command(argv)


_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\uac00-\ud7af]")
WHY_MIN_CJK, WHY_MIN_LATIN = 6, 12
WHY_DETAIL = "--why must say in plain words what the command is for (shown first on the phone)"
SERVICE_DETAIL = ("Agent J's own service never needs admin rights: it runs as you. Check `agentj service status` (it asks the "
                  "service itself); to switch harness use `agentj agent switch`.")
_AGENTJ_SVC = re.compile(r"(?:^|[\s/;&|('\"`])(?:agentj(?:-[\w.-]+)?|aj)\b[^;&|\n]*?\bservice\s+(?:start|restart|stop|install|uninstall)\b")
_MANAGER = re.compile(r"(?:^|[\s/;&|('\"`])(?:launchctl|systemctl)\b([^;&|\n]*)")


def own_service_command(cmd: str) -> bool:

    if _AGENTJ_SVC.search(cmd):
        return True
    labels = {"net.agentj.", "agentj.service"}
    try:
        from . import service
        labels.add(service.name())
    except Exception:
        pass
    for m in _MANAGER.finditer(cmd):
        tail = m.group(1)
        if any(n in tail for n in labels) or re.search(r"(?:^|[\s/])agentj(?:[\s.@]|$)", tail):
            return True
    return False


def why_problem(why: str, cmd: str) -> bool:

    w = " ".join(why.split())
    if len(w) < (WHY_MIN_CJK if _CJK.search(w) else WHY_MIN_LATIN):
        return True
    return w.lower() in " ".join(cmd.split()).lower()


def norm_sudo(req: dict) -> dict:
    argv = req.get("argv")
    if not isinstance(argv, list) or not 1 <= len(argv) <= 256 or \
            not all(isinstance(a, str) and a and "\x00" not in a and len(a) <= 4096 for a in argv):
        raise Refused("shape", "argv: 1–256 non-empty strings")
    cmd = shlex.join(argv)
    from .approval_review import safe_text
    if safe_text(cmd, 24000) != cmd:
        raise Refused("inline_credentials", "Use a managed credential reference, not a literal secret in command arguments.")
    if len(cmd) > 2000 or wire.text_problem(cmd.replace("\n", " ").replace("\t", " "), 2000):
        raise Refused("shape", "the command is too long to show on a phone (≤ 2000 characters)")
    cwd = req.get("cwd") or "/"
    if not isinstance(cwd, str) or not os.path.isabs(cwd) or not os.path.isdir(cwd):
        cwd = "/"
    cwd = os.path.realpath(cwd)
    if "\n" in cwd or wire.text_problem(cwd, 200):
        raise Refused("shape", "cwd: use a folder with a shorter name")
    timeout = req.get("timeout", CMD_TIMEOUT)
    if type(timeout) is not int or not 1 <= timeout <= CMD_TIMEOUT_MAX:
        raise Refused("shape", f"timeout: 1–{CMD_TIMEOUT_MAX} s")
    if sys.platform == "darwin" and re.search(r"with\s+administrator\s+privileges", cmd, re.I):
        raise Refused("local_authorization", "Use agentj sudo with the direct command; osascript administrator privileges opens a local dialog.")
    if own_service_command(cmd):
        raise Refused("agentj_service", SERVICE_DETAIL)
    why = _text(req.get("why"), 300, required=True, field="why")
    if why_problem(why, cmd):
        raise Refused("why", WHY_DETAIL)
    why = safe_text(why, 300)
    effect = safe_text(_text(req.get("effect"), 300, required=False, field="effect"), 300)
    from .elevate_helper import RULES
    mark = RULES["CWD"]
    if mark.strip() in why + effect:
        raise Refused("shape", "why / effect: Agent J adds the cwd line")
    if local_auth_risk():
        effect = (effect[:50] + "\n" + "本机 sudo 启用了生物验证，可能弹 Touch ID；此命令将拒绝执行。请在Agent J 主机前关闭 sudo Touch ID，见 /docs/keep-awake/。 / Local sudo biometrics may open Touch ID. Command will be refused; disable sudo Touch ID locally first. See /docs/keep-awake/.").strip()
    line = mark + cwd       # 0319 (026#2, N4): cwd shown + signed as effect's last line; the helper runs only there
    room = 299 - len(line.encode("utf-16-le")) // 2
    while effect and len(effect.encode("utf-16-le")) // 2 > room:
        effect = effect[:-2] + "…"
    effect = (effect + "\n" if effect else "") + line
    return {"kind": "sudo", "argv": list(argv), "cmd": cmd, "cwd": cwd, "timeout": timeout,
            "why": why, "effect": effect, "interpreter": interpreter_command(argv)}


def parse_dest(dest: str, name: str, cwd: str | None, state_root: pathlib.Path) -> dict:

    if not isinstance(dest, str) or not dest or len(dest) > 1024 or "\x00" in dest or wire.text_problem(dest, 1024):
        raise Refused("dest", "dest: env:<file>[#KEY] or file:<path>")
    mode, rest = ("env", dest[4:]) if dest.startswith("env:") else ("file", dest[5:]) if dest.startswith("file:") else ("", dest)
    key = name
    if "#" in rest and mode != "file":
        rest, key = rest.rsplit("#", 1)
        if not NAME_RE.fullmatch(key):
            raise Refused("dest", "the #KEY part is not a variable name")
    path = pathlib.Path(os.path.expanduser(rest))
    if not path.is_absolute():
        if not cwd or not os.path.isabs(cwd):
            raise Refused("dest", "relative destination without a working directory")
        path = pathlib.Path(cwd) / path
    path = pathlib.Path(os.path.normpath(path))
    if not mode:
        mode = "env" if path.name == ".env" or path.name.startswith(".env.") or path.suffix == ".env" else "file"
    parent = path.parent
    try:
        real_parent = parent.resolve(strict=True)
    except (OSError, RuntimeError):
        raise Refused("dest", "the destination folder does not exist") from None
    root = state_root.resolve()
    target = real_parent / path.name
    if target == root or root in target.parents or real_parent == root:
        raise Refused("dest", "never inside Agent J's own state directory")
    if path.is_symlink():
        raise Refused("dest", "the destination is a symlink")
    if path.exists():
        stt = path.lstat()
        if not path.is_file():
            raise Refused("dest", "the destination is not a regular file")
        if stt.st_uid != os.getuid():
            raise Refused("dest", "the destination belongs to another user")
    elif not os.access(real_parent, os.W_OK):
        raise Refused("dest", "the destination folder is not writable")
    return {"mode": mode, "path": str(target), "key": key,
            "show": (f"{target} ({key}=…)" if mode == "env" else str(target))}





_SYS_PW_NAME = re.compile(r"^(?:SUDO|ROOT|COMPUTER|SYSTEM|LOGIN|MAC|LINUX)(?:_LOGIN|_USER)?_?(?:PASS|PASSWORD|PW|PASSWD)$|"
                          r"^LOGIN_(?:PASS|PASSWORD|PW)$", re.I)
_SYS_PW_TEXT = re.compile(r"(?:电脑|本机|这台(?:电脑|机器|主机)?|sudo|系统登录)\s*的?\s*(?:登录|开机|用户)?\s*密码|"
                          r"\b(?:computer|sudo)(?:'s)?\s+password\b|\b(?:computer|mac|linux|system)(?:'s)?\s+login\s+password\b", re.I)



def system_password_ask(name: str, purpose: str) -> bool:

    return bool(_SYS_PW_NAME.search(name or "") or _SYS_PW_TEXT.search(purpose or ""))


SETTINGS_PAGES = {'keys': ('密钥', 'Keys'), 'mail': ('邮件通道', 'Mail channel'),
                  'provider': ('模型和 API Key', 'Models & API keys'), 'auth': ('AI 账户登录', 'AI account login')}


GROUP_CARD_TEXT_MAX = 300      # elevate.js drops a card whose why / purpose is longer than str(…, 300) (UTF-16 units)
_NAME_DROP = re.compile("[\u00ad\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u206f\ufeff「」〔〕]")


def _group_name(raw, limit):
    from .telegram import sanitize_label
    text = " ".join(_NAME_DROP.sub("", sanitize_label(raw)).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def group_trigger_line(host) -> str:
    """0313-open ruling 5 (ADR-uv-list stays: no group pre-refusal): a sudo / secret card a Telegram group turn triggered
    names that group in its own existing text, so the owner sees at a glance it was not self-initiated. Display only.
    Short by construction (r2 F1 / F4): name ≤ 24, member ≤ 16, bidi / zero-width / 「」〔〕 removed, no group ID."""
    from . import provenance
    s = provenance.turn_source(getattr(host, "agent", None))
    o = provenance._REQUEST.get()
    if o is not provenance._UNSET:
        s = provenance.stricter(s, o)
    if s.get("kind") != "telegram" or s.get("role") != "group":
        return ""
    sender, profile = s["sender"], s.get("profile")
    rows = ((getattr(host, "preferences", None) or {}).get("telegram") or {}).get("groups") or []
    row = next((r for r in rows if isinstance(r, dict) and r.get("id") == str(s["chat"])), None)
    label = _group_name(row.get("label"), 24) if row else ""
    who = _group_name(((row or {}).get("names") or {}).get(str(sender), ""), 16)
    who = who + " " if who else ""
    if str(getattr(host, "lang", "zh")).startswith("en"):
        what = f"Telegram group 「{label}」" if label else "a Telegram group"
        return f"〔Triggered by member {who}(ID {sender}) of {what} ({profile}), not by you〕"
    kind = {"family": "家庭群", "proxy": "报障群"}.get(profile, "群")
    what = f"Telegram {kind}「{label}」" if label else f"Telegram {kind}"
    return f"〔由 {what} 成员 {who}(ID {sender}) 的消息触发，不是你本人发起〕"


def with_group_line(line, text, limit=GROUP_CARD_TEXT_MAX) -> str:
    """line + newline + text, cut so the whole stays ≤ limit UTF-16 units; the group line always survives whole."""
    text = str(text or "")
    room = limit - wire.units(line) - 1
    if wire.units(text) > room:
        text = text.encode("utf-16-le")[:2 * max(0, room - 1)].decode("utf-16-le", "ignore") + "…"
    return line + "\n" + text


def settings_origin(host, card: dict) -> dict:
    """0.30.6: the source of a secret card the owner opened on a live paired Settings page (keys, provider, mail)."""
    en = str(getattr(host, 'lang', 'zh')).startswith('en')
    what = str(card.get('purpose') or card.get('name') or '')[:200]
    page = SETTINGS_PAGES.get(card.get('settings_origin'), ('通用', 'General'))
    return {'session': str(host.hist.epoch), 'message_id': None, 'root_message_id': None, 'channel': 'phone',
            'settings_page': page,
            'sender': 'You' if en else '你', 'text': (f'Settings · {page[1]} · you: ' if en else f'设置页 · {page[0]} · 你本人：') + what,
            'verified': True, 'suspicious': False, 'initiator': '遥控器设置 / Remote settings', 'task_record': '',
            'chain': [{'kind': 'settings', 'id': str(card.get('name') or '')[:80]}]}


KNOWN_HOSTS = ("openai.com", "anthropic.com", "openrouter.ai", "agentsrelay.net", "deepseek.com", "googleapis.com", "groq.com",
               "x.ai", "mistral.ai", "moonshot.cn", "moonshot.ai", "kimi.com", "volces.com", "elevenlabs.io", "cloudflare.com",
               "github.com", "telegram.org", "bigmodel.cn", "aliyuncs.com", "siliconflow.cn", "minimax.chat")


def _known_host(h) -> bool:
    return isinstance(h, str) and any(h == k or h.endswith("." + k) for k in KNOWN_HOSTS)


def _value_place_ok(vu: str) -> bool:
    u = urllib.parse.urlsplit(vu)
    return "{value}" not in vu or ("{value}" not in u.query + u.fragment + u.netloc and u.hostname == "api.telegram.org")   # review L1: exact host


def norm_secret(req: dict, state_root: pathlib.Path) -> dict:
    names = req.get("names")
    if "names" in req:
        if ("name" in req or not isinstance(names, list) or not 2 <= len(names) <= MAX_SECRET_KEYS
                or any(not isinstance(k, str) or not NAME_RE.fullmatch(k) for k in names)
                or len(set(names)) != len(names)):
            raise Refused("shape", "2–8 distinct variable names")
    else:
        name = req.get("name")
        if not isinstance(name, str) or not NAME_RE.fullmatch(name):
            raise Refused("shape", "name: a variable name like ELEVENLABS_API_KEY")
    purpose = _text(req.get("purpose"), 300, required=True, field="purpose")
    if any(system_password_ask(key, purpose) for key in (names or [name])):
        raise Refused("login_password", "Agent J 主机登录密码 / 管理员密码不能用密钥卡要：管理员命令用 `agentj sudo`。/ The Agent J host "
                                        "login or admin password is never asked for with a secret card; use `agentj sudo` "
                                        "for an admin command.")
    cwd = req.get("cwd") if isinstance(req.get("cwd"), str) else None
    dest = req.get("dest")
    d = parse_dest(dest, names[0] if names else name, cwd, state_root)
    vu, vh, vc = req.get("verify_url") or "", req.get("verify_header") or "", req.get("verify_cmd") or ""
    if names:
        if d["mode"] != "env" or "#" in dest:
            raise Refused("dest", "multiple keys require one env:<file> without #KEY")
        if vu or vh or vc:
            raise Refused("shape", "verification requires a single key")
        name = ", ".join(names)
        d["keys"] = tuple(names)
        d["show"], d["replace"] = d["path"], req.get("replace") is True
    if vu and vc:
        raise Refused("shape", "one check: --verify-url or --verify-cmd")
    verify = ""
    if vu:
        u = urllib.parse.urlsplit(vu if isinstance(vu, str) else "")
        local = u.hostname in ("127.0.0.1", "localhost", "::1")
        if not isinstance(vu, str) or len(vu) > 500 or wire.text_problem(vu, 500) or not u.hostname or \
                not (u.scheme == "https" or (u.scheme == "http" and local)) or "{value}" in u.netloc or "{value}" in u.scheme:
            raise Refused("shape", "verify-url: an https:// address")
        if not _value_place_ok(vu):          # 0319 R2-E: a header, or api.telegram.org's path (bot{value}); never a query
            raise Refused("shape", "verify-url: {value} only in --verify-header (Telegram bot tokens: the api.telegram.org path), never a query / 密钥只能放在请求头里（Telegram 机器人令牌可放路径）")
        vh = vh or "Authorization: Bearer {value}"
        if not isinstance(vh, str) or len(vh) > 200 or wire.text_problem(vh, 200) or vh.count("{value}") != 1 or ":" not in vh \
                or not re.fullmatch(r"[A-Za-z0-9-]{1,64}", vh.split(":", 1)[0].strip()):
            raise Refused("shape", "verify-header: 'Name: …{value}…'")
        verify = f"GET {vu}  ({vh})" + ("" if local or _known_host(u.hostname) else
                                          f" · 注意：{u.hostname} 不在 Agent J 认识的服务里，认得它再填 / not a service Agent J knows")
    elif vc:
        raise Refused("verify_cmd_disabled", "Command verification is disabled; use --verify-url instead.")
    return {"kind": "secret", "name": name, "purpose": purpose, "dest": d["show"], "dest_spec": d, "cwd": cwd or "/",
            "verify": verify, "verify_url": vu or "", "verify_header": vh if vu else "", "verify_cmd": vc or ""}



LOCAL_AUTH_HINT = ("本机可能弹 Touch ID/Apple Watch 验证，远程时无法继续；请在Agent J 主机前用 sudoedit /etc/pam.d/sudo_local "
                   "注释启用的 pam_tid.so/pam_reattach.so 行（旧配置检查 /etc/pam.d/sudo），保留密码认证；不要远程自动修改 PAM。"
                   " / Local Touch ID/Watch authorization may block remote use. At the Agent J host, use sudoedit to disable the "
                   "enabled biometric PAM lines, preserving password authentication. See /docs/keep-awake/.")


def local_auth_risk(pam_dir=None) -> list[str]:

    if sys.platform != "darwin":
        return []
    root = pathlib.Path(pam_dir or "/etc/pam.d")
    pending, seen, found = ["sudo"], set(), []
    while pending and len(seen) < 16:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        try:
            text = (root / name).read_text()
        except FileNotFoundError:
            continue
        except OSError:
            found.append("unreadable PAM: " + name)
            continue
        for line in text.splitlines():
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            if re.search(r"pam_(?:tid|reattach|watchid)\.so", line, re.I):
                found.append(name + ": " + line)
            m = re.match(r"auth\s+include\s+([a-zA-Z0-9_-]+)$", line)
            if m:
                pending.append(m[1])
    return found


def sudo_bin() -> str | None:
    from .fence import exe
    with contextlib.suppress(OSError):
        p = exe("sudo", "AGENTJ_SUDO_BIN")
        return p if os.stat(p).st_mode & stat.S_ISUID else None


def _cap(b: bytes) -> tuple[str, bool]:
    return b[:MAX_OUT].decode("utf-8", "replace"), len(b) > MAX_OUT


def collect_command(p, timeout: float, cancel=None, input_data=None, gate: bytes | None = None,
                    watch=None) -> tuple[bytes, bytes, bool, bool]:

    deadline = time.monotonic() + timeout
    buffers = [bytearray(), bytearray()]
    truncated, timed_out, stage = False, False, 0
    armed, tail, wait_until = gate is None, b"", time.monotonic() + PROMPT_WAIT
    with selectors.DefaultSelector() as sel:
        offset = 0
        def close_input():
            if p.stdin is not None and not p.stdin.closed:
                with contextlib.suppress(KeyError):
                    sel.unregister(p.stdin)
                p.stdin.close()
            if input_data is not None:
                wipe(input_data)
        if p.stdin is not None:
            os.set_blocking(p.stdin.fileno(), False)
            if input_data and armed:
                sel.register(p.stdin, selectors.EVENT_WRITE, 2)
            elif not input_data:
                close_input()
        for index, stream in enumerate((p.stdout, p.stderr)):
            os.set_blocking(stream.fileno(), False)
            sel.register(stream, selectors.EVENT_READ, index)
        while sel.get_map() or p.poll() is None:
            now = time.monotonic()
            if not armed and now >= wait_until:
                armed = True
                close_input()
            if now >= deadline or (not stage and cancel is not None and cancel.is_set()):
                timed_out = True
                close_input()
                if stage == 2:
                    break
                with contextlib.suppress(ProcessLookupError, PermissionError):
                    os.killpg(p.pid, 15 if stage == 0 else 9)
                stage += 1
                deadline = now + .5
            if watch is not None:
                watch.tick(p.pid)
            for key, _ in sel.select(.05):
                if key.data == 2:
                    try:
                        view = memoryview(input_data)
                        try:
                            offset += os.write(key.fileobj.fileno(), view[offset:offset + 4096])
                        finally:
                            view.release()
                    except BlockingIOError:
                        continue
                    except (BrokenPipeError, OSError):
                        close_input()
                        continue
                    if offset == len(input_data):
                        close_input()
                    continue
                try:
                    data = os.read(key.fileobj.fileno(), 65536)
                except BlockingIOError:
                    continue
                if not data:
                    sel.unregister(key.fileobj)
                    continue
                if watch is not None:
                    watch.data(key.data, data)
                if not armed:
                    if key.data == 0:
                        armed = True
                        close_input()
                    elif gate in tail + data:
                        armed = True
                        if p.stdin is not None and not p.stdin.closed:
                            sel.register(p.stdin, selectors.EVENT_WRITE, 2)
                    else:
                        tail = (tail + data)[-(len(gate) - 1):]
                buf = buffers[key.data]
                remaining = MAX_OUT + 256 - len(buf)
                buf.extend(data[:max(0, remaining)])
                truncated |= len(data) > remaining
        close_input()
        for stream in (p.stdout, p.stderr):
            stream.close()
    with contextlib.suppress(subprocess.TimeoutExpired):
        p.wait(timeout=.5)
    return bytes(buffers[0]), bytes(buffers[1]), timed_out, truncated


class _PasswordWatch:

    def __init__(self, watch, password):
        self.watch, self.password = watch, bytes(password)
        self.pending = [b"", b""]

    def tick(self, pid):
        self.watch.tick(pid)

    def data(self, index, chunk):
        value = (self.pending[index] + chunk).replace(self.password, b"<redacted>")
        hold = next((n for n in range(min(len(self.password) - 1, len(value)), 0, -1)
                     if value.endswith(self.password[:n])), 0)
        self.pending[index] = value[-hold:] if hold else b""
        if len(value) > hold:
            self.watch.data(index, value[:-hold] if hold else value)

    def finish(self):
        for index, value in enumerate(self.pending):
            if value:
                self.watch.data(index, b"<redacted>")
        self.pending = [b"", b""]
        self.password = b""


def run_sudo(argv: list[str], password: bytearray, cwd: str, timeout: int, sudo: str | None = None, cancel=None,
             watch=None, *, _verify_only=False) -> dict:

    if local_auth_risk():
        return {"result": "failed", "why": "local_auth_required", "code": None, "stdout": "", "stderr": "", "truncated": False,
                "detail": LOCAL_AUTH_HINT}
    sudo = sudo or sudo_bin()
    if not sudo:
        return {"result": "no_sudo", "code": None, "stdout": "", "stderr": "", "truncated": False}
    marker = "[agentj-" + secrets.token_hex(8) + "]"
    if watch is not None:
        watch.gate = marker.encode()
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "USER", "LOGNAME", "TZ", "TMPDIR")}
    env.update(LC_ALL="C", LANG="C")
    buf = bytearray(len(password) + 1)
    buf[:len(password)] = password
    buf[-1] = 0x0A
    try:
        p = subprocess.Popen([sudo, "-S", "-k", "-p", marker, *(["-v"] if _verify_only else ["--", *argv])],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, cwd=cwd, env=env, start_new_session=True)
    except OSError:
        wipe(buf)
        return {"result": "no_sudo", "code": None, "stdout": "", "stderr": "", "truncated": False}
    try:
        safe_watch = _PasswordWatch(watch, password) if watch is not None and password else watch
        try:
            out, err, timed_out, overflow = collect_command(p, timeout, cancel, buf, marker.encode(), safe_watch)
        finally:
            if isinstance(safe_watch, _PasswordWatch):
                safe_watch.finish()
        prompts = err.count(marker.encode())
        err = err.replace(marker.encode(), b"")
        if password:
            out = out.replace(bytes(password), b"<redacted>")
            err = err.replace(bytes(password), b"<redacted>")
        if timed_out:
            o, t1 = _cap(out)
            e, t2 = _cap(err.replace(marker.encode(), b""))
            return {"result": "timeout", "code": None, "stdout": o, "stderr": e, "truncated": overflow or t1 or t2}
    finally:
        wipe(buf)


    # A command that runs under NOPASSWD can print any text, including sudo's
    # own error wording. Only the repeated private prompt proves a failed attempt.
    if p.returncode != 0 and prompts >= 2:
        from .term_askpass import SUDO_WRONG

        return {"result": "bad_password", "code": p.returncode, "stdout": "", "stderr": "", "truncated": False,
                "wrong": SUDO_WRONG.search(err.decode("utf-8", "replace")) is not None}
    o, t1 = _cap(out)
    e, t2 = _cap(err)
    return {"result": "done", "code": p.returncode, "stdout": o, "stderr": e, "truncated": overflow or t1 or t2,
            "prompts": prompts}



def verify_sudo_password(password, cwd, timeout, sudo=None, cancel=None) -> str | None:
    """Verify a requested save after NOPASSWD, without running the command again.

    sudo -k -v ignores and does not update cached credentials. Some policies also
    waive authentication for -v: success without exactly one prompt is NOT proof.
    Only a fixed classification escapes this function, never validation output.
    """
    res = run_sudo([], password, cwd, min(timeout, 15), sudo, cancel, _verify_only=True)
    if res.get("result") == "done" and res.get("code") == 0:
        return None if res.get("prompts") == 1 else "verify:unverified"
    return {"bad_password": "verify:bad_password", "timeout": "verify:timeout",
            "no_sudo": "verify:unavailable"}.get(res.get("result"), "verify:failed")



def _env_value(v: str) -> str:
    if re.fullmatch(r"[A-Za-z0-9_./:@+=,-]*", v):
        return v
    return '"' + v.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`") + '"'


def _secret_bytes(spec, value, read_env):
    try:
        sval = value.decode("utf-8")
    except UnicodeDecodeError:
        raise Refused("value", "not UTF-8 text") from None
    if not sval or "\x00" in sval or (spec["mode"] == "env" and ("\n" in sval or "\r" in sval)):
        raise Refused("value", "empty, or a line break / NUL in the value")
    if spec["mode"] == "env":
        try:
            old = read_env()
        except FileNotFoundError:
            old = ""
        pat = re.compile(r"^(\s*(?:export\s+)?)" + re.escape(spec["key"]) + r"\s*=.*$")
        lines, done = [], False
        for ln in old.splitlines():
            m = pat.match(ln)
            if m:
                if not done:
                    lines.append(f"{m.group(1)}{spec['key']}={_env_value(sval)}")
                    done = True
                continue
            lines.append(ln)
        if not done:
            lines.append(f"{spec['key']}={_env_value(sval)}")
        data = ("\n".join(lines) + "\n").encode()
    else:
        data = sval.encode()
    return data



def write_secret(spec: dict, value: bytearray) -> None:
    path = pathlib.Path(spec["path"])
    if path.is_symlink():
        raise Refused("dest", "the destination became a symlink")
    data = _secret_bytes(spec, value, lambda: path.read_text("utf-8"))
    tmp = path.with_name("." + path.name + ".agentj-" + secrets.token_hex(4))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            diskq.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
        diskq.settle(path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    os.chmod(path, 0o600)


def _env_has_value(lines, key):
    pat = re.compile(r"^\s*(?:export\s+)?" + re.escape(key) + r"\s*=(.*)$")
    found = False
    for line in lines:
        if match := pat.match(line.rstrip("\r\n")):
            value = match[1].strip()
            found = bool(value) and value not in ('""', "''")
    return found


def dest_has_value(spec: dict) -> bool:

    path = pathlib.Path(spec.get("path") or "")
    try:
        if not spec.get("path") or path.is_symlink() or not path.is_file():
            return False
        if spec.get("mode") != "env":
            return path.stat().st_size > 0
        with open(path, encoding="utf-8", errors="replace") as f:
            return _env_has_value(f, spec["key"])
    except (OSError, KeyError, ValueError):
        return False


def fingerprint(value: bytearray) -> str:
    return "sha256:" + hashlib.sha256(value).hexdigest()[:8]


def _key_hint(card: dict, value: bytearray) -> dict:

    from . import keyhint
    if card.get("verify_url") and keyhint.looks_short(len(value), card.get("name"), card.get("verify_url"), value):
        return {"key_hint": "short"}
    return {}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def _verification_request(card, value=None):
    """Build the same GET for card inspection (unfilled template) and actual verification."""
    name, template = card['verify_header'].split(':', 1)
    url, header = card['verify_url'], template.strip()
    if value is not None:
        url = url.replace('{value}', urllib.parse.quote(value, safe=''))
        header = header.replace('{value}', value)
    return urllib.request.Request(url, method='GET', headers={name.strip(): header, 'User-Agent': 'agentj'})


def verify_secret(card: dict, value: bytearray) -> dict:

    sval = value.decode("utf-8", "replace")
    try:
        if not _value_place_ok(str(card.get("verify_url") or "")):     # 0319 R2-E, also for a card saved before the rule
            return {"verify": "fail", "detail": "value_in_url"}
        if card.get("verify_url"):
            req = _verification_request(card, sval)
            opener = urllib.request.build_opener(_NoRedirect)
            try:
                with opener.open(req, timeout=15) as r:
                    code = r.status
            except urllib.error.HTTPError as e:
                code = e.code
            except (urllib.error.URLError, OSError, ValueError):
                return {"verify": "fail", "detail": "network"}
            return {"verify": "ok" if 200 <= code < 300 else "fail", "detail": f"HTTP {code}"}
        if card.get("verify_cmd"):

            return {"verify": "fail", "detail": "command_disabled"}
        return {"verify": "skipped", "detail": ""}
    except (urllib.error.URLError, OSError, ValueError):
        return {"verify": "fail", "detail": "network"}
    finally:
        sval = None



def ledger_path(st) -> pathlib.Path:
    return st.root / "elevate.json"


def log_path(st) -> pathlib.Path:
    return st.root / "elevate.log"


def read_ledger(st) -> dict:
    try:
        d = json.loads(ledger_path(st).read_text())
    except (FileNotFoundError, ValueError, UnicodeDecodeError):
        return {"fails": 0, "level": 0, "until": 0}
    except OSError:
        return {"fails": LOCK_AFTER, "level": 1, "until": time.time() + LOCK_MAX}
    num = lambda k: d.get(k) if isinstance(d.get(k), (int, float)) and not isinstance(d.get(k), bool) else 0
    return {"fails": int(num("fails")), "level": int(num("level")), "until": float(num("until"))}


def locked_for(st, now: float | None = None) -> int:
    left = read_ledger(st)["until"] - (time.time() if now is None else now)
    return max(0, int(left + 0.999))


def note_password(st, ok: bool) -> int:

    d = read_ledger(st)
    if ok:
        d = {"fails": 0, "level": max(0, d["level"] - 1) if d["until"] < time.time() else d["level"], "until": d["until"]}
    else:
        d["fails"] += 1
        if d["fails"] >= LOCK_AFTER:
            secs = min(LOCK_MAX, LOCK_BASE * (2 ** d["level"]))
            d = {"fails": 0, "level": d["level"] + 1, "until": time.time() + secs}
    st.write_private(ledger_path(st), json.dumps(d).encode())
    return locked_for(st)


def audit(st, card: dict | None, **kw) -> dict:
    rec = {"ts": int(time.time())}
    if card:
        rec.update(kind=card["kind"], id=card["id"], shown_sha256=card["digest"])
        if card["kind"] == "sudo":
            rec["argv_sha256"] = hashlib.sha256(json.dumps(card["argv"], ensure_ascii=False).encode()).hexdigest()
        elif card["kind"] == "login":
            rec["device"] = card.get("only")
        elif card["kind"] == "vshare":
            rec["device"] = card.get("dev")
        else:
            rec["name"] = card["name"]
            rec["dest_sha256"] = _h(card["dest_spec"]["path"])
    rec.update({k: v for k, v in kw.items() if v is not None})
    st.append_private(log_path(st), json.dumps(rec, ensure_ascii=False))
    return rec


def read_log(st) -> list[dict]:
    try:
        lines = log_path(st).read_text().splitlines()
    except FileNotFoundError:
        return []
    out = []
    for ln in lines:
        with contextlib.suppress(ValueError):
            r = json.loads(ln)
            if isinstance(r, dict):
                out.append(r)
    return out


def results_path(st) -> pathlib.Path:
    return st.root / RESULTS_NAME


def read_results(st) -> dict:

    try:
        d = json.loads(results_path(st).read_text())
    except (OSError, ValueError, UnicodeDecodeError):
        return {}
    return {k: v for k, v in d.items() if isinstance(k, str) and _ID.fullmatch(k) and isinstance(v, dict)} if isinstance(d, dict) else {}


def remember(st, rid: str, rec: dict) -> None:

    d = read_results(st)
    d[rid] = {**d.get(rid, {}), **rec, "id": rid, "at": int(time.time())}
    keep = sorted(d.items(), key=lambda kv: kv[1].get("at", 0))[-RESULTS_KEEP:]
    with contextlib.suppress(OSError):
        st.write_private(results_path(st), json.dumps(dict(keep), ensure_ascii=False).encode())


def check_record(st, r: dict) -> str:

    if r.get("kind") in ("secret_out", "keys"):
        return "passkey" if r.get("passkey") == "uv" else "unsigned"
    if not r.get("sig"):
        return "unsigned"
    try:
        sk, sig = wire.unb64u(r.get("sk") or ""), wire.unb64u(r["sig"])
        if r.get("decision") == "stop":
            from . import controls
            ok = controls.verify(sk, sig, r["channel"], r["device"], "elev_stop", r["n"], r["sig_ts"],
                                 controls.object_digest("elev_stop", {"id": r["id"]}))
            if not ok:
                raise ValueError("stop")
            cur = st.sign_key(str(r.get("device")))
            return "ok_removed" if cur is None else ("ok" if cur == sk else "bad")
        msg = signed_message(r["channel"], r["device"], r["id"], r["kind"], r["decision"], r["n"], r["sig_ts"],
                             r["shown_sha256"], r.get("ct_sha256"), r.get("grant_sha256"))
        Ed25519PublicKey.from_public_bytes(sk).verify(sig, msg)
    except (InvalidSignature, ValueError, KeyError, TypeError):
        return "bad"
    cur = st.sign_key(str(r.get("device")))
    return "ok_removed" if cur is None else ("ok" if cur == sk else "bad")




def _chat_file_id(path, *, directory=None):
    # With a directory fd, check the exact entry used by the atomic commit.
    try:
        row = os.stat(path, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(row.st_mode) or row.st_uid != os.getuid():
        raise Refused("dest", "the destination changed")
    return row.st_dev, row.st_ino, row.st_mtime_ns, row.st_size


_CHAT_BINDING_KEY = secrets.token_bytes(32)


def _chat_key_revision(text, key):
    # A file can hold several unrelated requests. Bind just the selected assignments, without retaining their values.
    pat = re.compile(r"^\s*(?:export\s+)?" + re.escape(key) + r"\s*=")
    digest = hashlib.blake2b(key=_CHAT_BINDING_KEY, digest_size=32)
    for line in text.splitlines():
        if pat.match(line):
            digest.update(line.encode() + b"\n")
    return digest.hexdigest()


def _dest_keys(spec):
    return spec.get('keys') or (spec['key'],)


def _env_revisions(text, spec):
    if keys := spec.get('keys'):
        return tuple(_chat_key_revision(text, key) for key in keys)
    return _chat_key_revision(text, spec['key'])


def _chat_read_env(name, dfd, expected):
    from . import approval_special
    if expected is None:
        return ""
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
    with os.fdopen(fd, 'r', encoding='utf-8') as old:
        row = os.fstat(fd)
        if (row.st_dev, row.st_ino, row.st_mtime_ns, row.st_size) != expected:
            raise approval_special.AuthorityChanged()
        return old.read()


def _chat_location(spec):
    path = pathlib.Path(spec['path'])
    dfd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        parent = os.fstat(dfd)
        entry = _chat_file_id(path.name, directory=dfd)
        target = entry
        if spec['mode'] == 'env':
            target = _env_revisions(_chat_read_env(path.name, dfd, entry), spec)
            if _chat_file_id(path.name, directory=dfd) != entry:
                raise Refused('dest', 'the destination changed')
        return (parent.st_dev, parent.st_ino), target
    finally:
        os.close(dfd)


def _write_chat_secret(card, value, guard, state):
    """Keep reads, temporary data and the final replacement inside the originally approved directory."""
    from . import approval_special
    binding = _write_binding(card)
    spec, location = card['dest_spec'], binding.location
    path = pathlib.Path(spec['path'])
    dfd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    tmp = None
    try:
        parent = os.fstat(dfd)
        entry = _chat_file_id(path.name, directory=dfd)
        def check():
            guard()
            if (any(key.version != version for key, version in binding.versions)
                    or (parent.st_dev, parent.st_ino) != location[0] or not os.path.samestat(parent, path.parent.stat())
                    or _chat_file_id(path.name, directory=dfd) != entry):
                raise approval_special.AuthorityChanged()
        check()
        text, target = '', entry
        if spec['mode'] == 'env':
            text = _chat_read_env(path.name, dfd, entry)
            target = _env_revisions(text, spec)
        if target != location[1]:
            raise approval_special.AuthorityChanged()
        if spec.get('keys'):
            lines = text.splitlines()
            if not spec['replace'] and any(_env_has_value(lines, key) for key in spec['keys']):
                raise Refused('replace_required')
            data = _batch_secret_bytes(spec, value, text)
        else:
            data = _secret_bytes(spec, value, lambda: text)
        name = '.agentj-' + secrets.token_hex(16)
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dfd)
        tmp = name
        with os.fdopen(fd, 'wb') as out:
            out.write(data)
            out.flush()
            os.fchmod(out.fileno(), 0o600)
            diskq.fsync(out.fileno())
        async def commit():
            # Pair removal (including other Host processes) uses this same allowlist lock.
            # The Host loop orders stop, turn changes and all chat commits. No await between check and rename.
            while True:
                guard()
                try:
                    from . import switch_harness
                    with contextlib.ExitStack() as locks:
                        if '_switch_input' in card:
                            if not switch_harness._LOCK.acquire(blocking=False):
                                raise BlockingIOError
                            locks.callback(switch_harness._LOCK.release)
                        locks.enter_context(state.devices_lock(blocking=False))
                        check()
                        os.replace(tmp, path.name, src_dir_fd=dfd, dst_dir_fd=dfd)
                        for key, _ in binding.versions:
                            key.version += 1
                        card['_chat_committed'] = True
                        return
                except BlockingIOError:
                    await asyncio.sleep(0.01)
        asyncio.run_coroutine_threadsafe(commit(), card['_chat_loop']).result()
        tmp = None
        os.fsync(dfd)  # durable entry before the chat or OpenCode switch reports a saved key
    finally:
        if tmp is not None:
            with contextlib.suppress(OSError):
                os.unlink(tmp, dir_fd=dfd)
        os.close(dfd)


def _chat_display(value, limit):
    from . import approval_review
    text = approval_review.safe_text(value, limit)
    if wire.units(text) > limit:
        return text.encode('utf-16-le')[:2*(limit-1)].decode('utf-16-le', 'ignore') + '…'
    return text


def _chat_http_target(card):
    # Fragments are not part of an HTTP request target. Limit this chat lane to a
    # single unambiguous URL and end-server headers; do not assign it proxy credentials.
    raw = card['verify_url']
    if not raw:
        return
    if raw.count('#') > 1 or any(ord(ch) <= 32 or ord(ch) == 127 for ch in raw):
        raise Refused('shape', 'verify-url: use one HTTP destination with URL-encoded characters')
    target = raw.partition('#')[0]  # preserve the exact HTTP path, including an empty query or path parameter
    card['verify_url'] = target
    request = _verification_request(card)
    # urllib has already decoded the authority and normalized header names and templates.
    # IPv6 zone IDs and other unambiguous percent encodings remain valid.
    from http import client
    authority = request.host
    header = card['verify_header'].split(':', 1)[0].strip().casefold()
    try:
        effective = urllib.parse.urlsplit('//' + authority)
        if not effective.hostname or effective.netloc != authority or effective.username is not None or '\\' in authority:
            raise ValueError()
        effective.hostname.encode('idna')
        # Build only the request line and header buffer. http.client does not connect or send
        # until endheaders(); its own parser and encoders decide what can be transmitted.
        probe = client.HTTPConnection(authority)
        if effective.port is not None and effective.port != probe.port:
            raise ValueError()
        probe.putrequest(request.get_method(), request.selector, skip_host=True, skip_accept_encoding=True)
        probe.putheader('Host', authority)
        for name, value in request.header_items():
            if name.casefold() != 'connection':  # urllib sets Connection: close at transmission
                if any((ord(ch) < 32 and ch != '\t') or ord(ch) == 127 for ch in value):
                    raise ValueError()
                probe.putheader(name, value)
    except (client.HTTPException, UnicodeError, ValueError):
        raise Refused('shape', 'verify: use an encoded HTTP target and a valid header template') from None
    if header.startswith('proxy-') or header in ('host', 'content-length', 'transfer-encoding', 'upgrade',
                                                  'keep-alive', 'te', 'trailer', 'expect'):
        raise Refused('shape', 'verify-header: use an end-server credential header')


def _chat_verifier(card):
    # An opaque route distinguishes actions without showing URL data; numbered fields identify
    # exactly where the value is substituted, including repeated query names and custom templates.
    url = urllib.parse.urlsplit(card['verify_url'])
    request = _verification_request(card)
    selector = request.selector or '/'
    route = hashlib.blake2b(selector.encode('ascii'), key=_CHAT_BINDING_KEY, digest_size=6).hexdigest()
    header = card['verify_header'].split(':', 1)[0].strip()
    locations = []
    if header.casefold() not in ('user-agent', 'connection'):  # fixed by verify_secret / urllib.do_open
        locations.append('header ' + header)
    if '{value}' in url.path:
        locations.append('URL path')
    fields = {'name': [], 'value': []}
    for index, field in enumerate(url.query.split('&'), 1):
        name, _, template = field.partition('=')
        for which, part in (('name', name), ('value', template)):
            if '{value}' in part:
                fields[which].append(str(index))
    for which, indices in fields.items():
        if indices:
            locations.append('URL query #' + ',#'.join(indices) + f' ({which})')
    delivery = ', '.join(locations) if locations else 'no value sent'
    return _chat_display(f"GET {request.type}://{request.host} · route {route} · {delivery}", 800)


class _EnvKey:
    """Live cards that target the same env key share a Host-only commit counter."""
    version = 0


@dataclass(frozen=True)
class _BoundDestination:
    location: tuple
    versions: tuple


def _write_binding(card):
    chat = card.get('_chat_input')
    return chat.destination if chat is not None else card.get('_switch_input') or card.get('_batch_input')


def _batch_secret_bytes(spec, value, text):
    keys = spec['keys']
    try:
        values = json.loads(value.decode('utf-8'))
        if not isinstance(values, list) or len(values) != len(keys) or any(
                not isinstance(entry, str) or not entry.strip() or entry.splitlines() != [entry] for entry in values):
            raise ValueError
        for key, entry in zip(keys, values):
            encoded = bytearray(entry, 'utf-8')
            try:
                text = _secret_bytes({**spec, 'key': key}, encoded, lambda: text).decode('utf-8')
            finally:
                wipe(encoded)
    except (UnicodeError, ValueError, RecursionError):
        raise Refused('value', 'one text value is required for each key') from None
    return text.encode('utf-8')


def _chat_target(card):
    from . import approval_review
    keys = ('name', 'dest_spec', 'verify_url', 'verify_header', 'verify_cmd', 'verify_before_write')
    return approval_review.digest([card.get(k) for k in keys])


@dataclass(frozen=True)
class _ChatInput:
    request: dict
    agent: object
    session: str
    message: int
    target: str
    destination: _BoundDestination
    report: object = None

    def valid(self, host, card):
        return (host.agent is self.agent and str(host.hist.epoch) == self.session and card.get('kind') == 'secret'
                and (card.get('dest_spec') or {}).get('mode') in ('file', 'env')
                and 'sink' not in card and not any(k in card for k in ('settings_origin', 'only', 'button_only'))
                and self.target == _chat_target(card))


def _pins_live_context(c: dict) -> bool:
    """Pin reviewed secret destination writes. Terminal login and sink cards survive turn changes."""
    return bool(c.get('review_adapter') is not None and c.get('kind') == 'secret' and not callable(c.get('sink')))


def _pins_sink_write(c: dict) -> bool:
    """Bind a reviewed secret sink at acceptance. Recheck validating sinks immediately before write."""
    return bool(c.get('review_adapter') is not None and c.get('kind') == 'secret' and callable(c.get('sink')))


_SINK_WRITE_GATE = contextvars.ContextVar('agentj_sink_write_gate', default=None)


def sink_write_gate(validated: bool = True) -> None:
    """After validation, recheck authority and source before writing. Active only inside Elevator._save."""
    gate = _SINK_WRITE_GATE.get()
    if gate is not None:
        gate(validated)


_VALIDATING_SINK = '_agentj_validating_sink'


def validating_sink(fn):
    """Host-only validating sinks must call sink_write_gate between validation and write.
    Elevator._save rejects saved results if the gate was skipped or lost across threads."""
    setattr(fn, _VALIDATING_SINK, True)
    return fn


def is_validating_sink(fn) -> bool:
    return getattr(fn, _VALIDATING_SINK, False) is True

class Elevator:


    def __init__(self, host):
        self.host = host
        self.st = host.st
        self.cards: dict[str, dict] = {}
        self.bg: set[asyncio.Task] = set()
        self.completed: dict[str, dict] = {}
        self.secret_waiters: dict[str, int] = {}
        self.review_requests: set[asyncio.Task] = set()
        self.review_operations: dict[str, dict] = {}
        self._chat_env_keys = weakref.WeakValueDictionary()
        self.server = None
        self.sudo = None
        self.helper_status = None
        self.helper_cmd = None
        from .secret_out import Outbox
        self.out = Outbox(self)
        from .browser_login import LoginCards
        self.login = LoginCards(self)
        self.creator = browser_authority.CreatorGrants(host)
        from .screenhelp import HelpCards
        self.help = HelpCards(self)
        from .contacts_serve import ContactService
        self.contacts = ContactService(self)
        self._upgrade_mem: dict = {}
        from .elevate_grant import GrantBook
        self.grants = GrantBook(self)

    @property
    def sock_path(self) -> pathlib.Path:
        return self.st.perm_dir / SOCK_NAME

    async def start(self) -> None:

        for rid, r in read_results(self.st).items():
            if r.get("result") == "pending":
                remember(self.st, rid, {"result": "gone", "why": "restart"})
        self.st.perm_dir.mkdir(mode=0o700, exist_ok=True)
        os.chmod(self.st.perm_dir, 0o700)
        with contextlib.suppress(FileNotFoundError):
            self.sock_path.unlink()
        old = os.umask(0o077)
        try:
            self.server = await asyncio.start_unix_server(self.on_client, path=str(self.sock_path), limit=MAX_FRAME)
        finally:
            os.umask(old)
        os.chmod(self.sock_path, 0o600)
        os.environ[ENV] = str(self.sock_path)

    async def stop(self) -> None:
        if os.environ.get(ENV) == str(self.sock_path):
            os.environ.pop(ENV, None)
        for c in self.cards.values():
            if c.get("cancel") is not None:
                c["cancel"].set()
        self.grants.clear("gone")
        if queue := self.__dict__.get("secret_queue"):
            queue.close()
        self.cancel_all('gone')
        if self.review_requests:
            await asyncio.gather(*list(self.review_requests), return_exceptions=True)
        if self.bg:
            await asyncio.gather(*list(self.bg), return_exceptions=True)
        self.cancel_all("gone")
        self.out.end_all("gone")
        self.login.end_all("gone")
        self.help.end_all("gone")
        self.contacts.end_all("gone")
        if self.server:
            self.server.close()
            with contextlib.suppress(FileNotFoundError):
                self.sock_path.unlink()


    def helper_devices(self) -> list[str]:

        try:
            from . import elevate_helper
            h = self.helper_status() if self.helper_status else elevate_helper.status()
        except Exception:
            return []
        if not h.get("installed") or h.get("channel") != self.host.channel:
            return []
        return sorted(d for d in h.get("devices") or [] if self.st.sign_key(d) and self.st.passkey_of_device(d))

    def card_msg(self, c: dict, s=None) -> dict:
        m = {"t": "elev", "id": c["id"], "kind": c["kind"], "n": c["nonce"], "epk": wire.b64u(c["epk"]),
             "ttl": max(0, int(c["deadline"] - time.monotonic())), "tries": TRIES - c["fails"]}
        if c.get("busy"):
            m.update(state="running", ttl=0, elapsed=max(0, int(time.monotonic() - c["started"])), timeout=c.get("timeout", 0))
            if c.get("live") is not None and c["live"].started:
                m["phase"] = "started"
        if c["fails"]:
            m["bad"] = c["fails"]
        if c["kind"] == "sudo":
            m.update(cmd=c["cmd"], why=c["why"], effect=c.get("effect") or "", interpreter=interpreter_command(c["argv"]))
            if c.get("helper"):
                m["helper"] = list(c["helper"])
            if c.get("grant"):
                m["grant"] = dict(c["grant"])
            v = None if c.get("_single_use") else self._vault_view(c, s.device if s is not None else None)
            if v is not None:
                m["v"] = v
            if c.get("stale"):
                m["stale"] = 1
        elif c["kind"] == "login":
            m["term"] = c["term"]
            if isinstance(c.get("assist_gid"), str):
                m["assist_gid"] = c["assist_gid"]
        elif c["kind"] == "vshare":
            m.update(dev=c["dev"], name=c["name"], cred=c["cred"], paired=c["paired"], flags=list(c["flags"]), tries=1)
            v = self._vault_view(c, s.device if s is not None else None)
            if v is not None:
                m["v"] = v
        else:
            m.update(name=c["name"], purpose=c["purpose"], dest=c["dest"], verify=c.get("verify") or "")
            if c.get("key_scope") == "tts":
                m["key_scope"] = "tts"
            if keys := (c.get('dest_spec') or {}).get('keys'):
                m['names'] = list(keys)
        if c.get("auth"):
            m["auth"] = dict(c["auth"])


        m["reason"] = c.get("reason", "")


        m["passkey_required"] = c["kind"] != "sudo" and not c.get("button_only")
        if c.get("button_only"):
            m["button_only"] = True
        if c["kind"] == "sudo":
            m["helper_uv"] = int(s is not None and s.device in (c.get("helper") or []))
        pk = self.st.passkey_of_device(s.device) if s is not None and s.device else None
        if pk:
            m["fa"], m["fa_s"] = pk["id"], passkey.pk_state(pk)
        from . import approval_special
        return approval_special.decorate(c, m)

    async def _to_phones(self, obj_fn, only=None) -> None:
        if not only:
            return await self.host._send_ready(obj_fn)
        targets = {only} if isinstance(only, str) else set(only)
        for s in list(self.host.sessions.values()):
            if s.state == "ready" and s.device in targets and self.st.is_allowed(s.pub):
                await self.host.send_app(s, obj_fn(s))

    async def _deliver_card(self, obj_fn, only=None, rid=None) -> dict:
        from . import approval_delivery, approval_special
        card = self.cards.get(rid)
        def frame(session):
            message = obj_fn(session)
            if not card or card["kind"] != "sudo" or message.get("t") != "elev":
                return message
            future = card["fut"]
            return approval_delivery.observe_special(self.host, session, message, lambda: (
                self.cards.get(rid) is card and future is card["fut"] and not future.done()
                and not card.get("busy") and self._sees(card, session)
                and card.get("nonce") == message.get("n") and card.get("review_state", "pending") == "pending"
                and approval_special.source_allows(card, self.host)
            ))
        result = await approval_delivery.deliver(self.host, frame, rid=rid, only=only)
        if result["failed"]:
            self.st.log("elev_delivery", id=rid, result="transport_failed")
        if result["queued"] and not result["accepted"]:
            self.host._remind_offline()
        return result

    def _remind_card(self, c: dict) -> None:
        if not c.get("busy") and not c.get("offline_reminded") and not self.host._online_approvers():
            c["offline_reminded"] = True
            self.st.log("elev_delivery", id=c["id"], kind=c["kind"], result="offline")
            self.host._remind_offline()

    def _sees(self, c: dict, s) -> bool:
        only = c.get("only")
        if not only:
            return True
        return s is not None and (s.device == only if isinstance(only, str) else s.device in only)


    def _temporary(self, device: str | None) -> bool:

        with contextlib.suppress(Exception):
            from . import term_store
            e = term_store.entry(term_store.read_config(self.st), device)
            return bool(e and "until" in e)
        return True

    def _vault_has(self, c: dict, device: str | None) -> bool:
        from . import term_vault
        return bool(device) and device not in c.setdefault("no_vault", set()) and not self._temporary(device) and \
            term_vault.has_prf(self.st, device)

    def _vault_view(self, c: dict, device: str | None) -> dict | None:

        if not device or not self.st.passkey_of_device(device) or self._temporary(device):
            return None
        from . import term_vault
        vv = c.setdefault("vv", {}).setdefault(device, {"save": secrets.token_bytes(32), "vn": secrets.token_bytes(32)})
        if self._vault_has(c, device):
            m = term_vault.wrap_meta(self.st, device)
            return {"has": 1, "vs": wire.b64u(m["salt"]), "vn": wire.b64u(vv["vn"])}
        if c["kind"] == "vshare":
            return None
        return {"has": 0, "vs": wire.b64u(vv["save"])}

    def _arm(self, c: dict) -> None:

        old = c.get("priv")
        c["priv"] = X25519PrivateKey.generate()
        c["epk"] = _raw_pub(c["priv"])
        c["nonce"] = secrets.token_hex(16)
        c["deadline"] = time.monotonic() + TTL[c["kind"]]
        del old

    def open_msgs(self, s) -> list[dict]:

        return [self.card_msg(c, s) for c in list(self.cards.values()) if not c["fut"].done() and self._sees(c, s)]

    def all_open_msgs(self, s) -> list[dict]:

        return (self.open_msgs(s) + self.out.open_msgs(s) + self.login.open_msgs(s) + self.help.open_msgs(s)
                + self.contacts.open_msgs(s))

    def completed_msgs(self, s=None) -> list[dict]:
        return [dict(m) for m in self.completed.values()]

    async def on_ready(self, s) -> None:
        for m in self.completed_msgs(s) + self.open_msgs(s):
            await self.host.send_app(s, m)
        await self.grants.on_ready(s)
        await self.out.on_ready(s)
        await self.login.on_ready(s)
        await self.help.on_ready(s)
        await self.contacts.on_ready(s)

    def _saved_elsewhere(self, c: dict, res: dict) -> None:

        def target(x):
            d = x.get("dest_spec") or {}
            return x.get("name"), d.get("mode"), d.get("path"), d.get("key")
        for o in list(self.cards.values()):
            if c.get('_switch_input') is not None or o.get('_switch_input') is not None:
                continue
            # A verified chat receipt belongs to its exact signed operation, never to a Settings request.
            if c.get('_chat_input') is not None or o.get('_chat_input') is not None:
                if not (c.get('_chat_input') is not None and o.get('_chat_input') is not None and
                        c.get('_chat_operation') == o.get('_chat_operation')):
                    continue
            if o is not c and o["kind"] == "secret" and not o.get("busy") and target(o) == target(c):
                self._finish(o, {"result": "saved", "elsewhere": True, **({"receipt": res["receipt"]} if res.get("receipt") else {})})

    def _finish(self, c: dict, result: dict) -> None:
        if not c["fut"].done():
            adapter = c.get('review_adapter')
            if adapter is not None and result.get('result') != 'retry':
                adapter.ended(result.get('result'))
            c["fut"].set_result(result)

    def _sudo_verification_failed(self, c, why, *, result="verification_failed", **fields):
        self._finish(c, {"result": result, "outcome": "verification_failed", "why": why, **fields})

    def cancel_all(self, result: str) -> None:
        for c in list(self.cards.values()):
            if not c.get("busy"):
                self._finish(c, {"result": result})
            elif result == "stopped" and c.get('_chat_input') is not None:
                c["cancel"].set()
        if result == "stopped":
            self.creator.clear()
            self.grants.clear(result)
            self.out.end_all(result)
            self.login.end_all(result)
            self.help.end_all(result)
            self.contacts.end_all(result)

    async def request_native_scheduler(self, authority) -> dict:
        from . import native_scheduler_control as native
        if type(authority) is not native._NativePlan or authority.host is not self.host:
            raise Refused('native_authority')
        authority.live()
        english = getattr(self.host, 'lang', 'zh') == 'en'
        restoring = authority.target['op'] == 'restore'
        operation = ('Restore' if restoring else 'Disable') if english else ('恢复' if restoring else '停用')
        card = {'kind':'sudo', 'argv':['native-scheduler-fixed-plan'],
                'cmd':operation + (' system scheduled task ' if english else '系统定时任务 ') + authority.target['id'],
                'why':('Confirm the host administrator password for this task.' if english else '确认主机管理员密码以操作这个任务。'),
                'effect':('Only this task’s schedule changes. Disabling keeps the task and can be reversed.' if english
                          else '只改这个任务的调度，停用不删除，可恢复。'),
                'cwd':'/', 'timeout':120, 'only':authority.session.device,
                '_native_scheduler_nonce':authority.nonce,
                '_native_scheduler_plan_digest':authority.digest,
                '_native_scheduler_bootstrap_digest':authority.bootstrap_digest}
        authority.request_card = card
        return await self.request(card)

    def _native_plan(self, card):
        from . import native_scheduler_control as native
        nonce = card.get('_native_scheduler_nonce')
        authority = self.host.__dict__.get('_native_scheduler_plans', {}).get(nonce)
        if type(authority) is native._NativePlan and authority.host is self.host and authority.card is card:
            return authority
        return None

    def _source_allows(self, card):
        from . import approval_special
        if '_owner_live' in card and not card['_owner_live']():
            return False
        if '_switch_job' in card:
            live = self.host.__dict__.get('_switch_key_guards', {}).get(card['_switch_job'])
            if not live or not live():
                return False
        if card.get('kind') in ('login', 'vshare') and '_term_native' in card:
            desk = getattr(self.host, 'term_desk', None)
            live = getattr(desk, 'native_cards', None)
            adapter = card.get('review_adapter')
            return bool(live is not None and card['_term_native'] in live and not self.host.stopped()
                        and adapter is not None and adapter.card is card and adapter.host is self.host and not adapter.terminal
                        and self.host.__dict__.get('_approval_special', {}).get(adapter.rid) is adapter)
        if '_native_scheduler_nonce' not in card:
            return approval_special.source_allows(card, self.host)
        authority = self._native_plan(card)
        try:
            if authority is None or not authority.live():
                return False
            adapter = card.get('review_adapter')
            if adapter is None:
                return True
            source = adapter.envelope['source']
            quoted_by_owner = source.get('suspicious') is True and (source.get('root') or {}).get('verified') is True
            return (adapter.card is card and adapter.host is self.host and not adapter.terminal
                    and self.host.__dict__.get('_approval_special', {}).get(adapter.rid) is adapter
                    and source.get('verified') is True and (source.get('suspicious') is not True or quoted_by_owner))
        except Exception:
            return False

    async def request(self, card: dict, gone: asyncio.Future | None = None, on_card=None) -> dict:
        return await self._request(card, gone, on_card)

    async def _request(self, card, gone, on_card, *, _chat=None, _owner_live=None):
        from . import approval_review, provenance
        paired = provenance._PAIRED_REQUEST.get()
        creator_live = _owner_live
        if paired is not provenance._UNSET:
            source = provenance._paired_source()
            if source is provenance._UNSET or not provenance.is_owner(source):
                return {'result': 'refused', 'why': 'authority_changed'}
            creator_live = paired[1]  # real creator checked above; never infer owner from worker context
        settings = (approval_review.origin_scope(settings_origin(self.host, card))
                    if creator_live is not None and card.get('kind') == 'secret' and card.get('settings_origin') in SETTINGS_PAGES
                    else contextlib.nullcontext())
        with settings:
            return await self._request_scoped(card, gone, on_card, creator_live, _chat=_chat)

    def _destination_binding(self, spec):
        if spec['mode'] != 'env':
            return _BoundDestination(_chat_location(spec), ())
        with self.st.file_lock('chat-env-write'):
            keys = [self._chat_env_keys.setdefault((spec['path'], key), _EnvKey()) for key in _dest_keys(spec)]
            return _BoundDestination(_chat_location(spec), tuple((key, key.version) for key in keys))

    async def _request_scoped(self, card, gone, on_card, creator_live, *, _chat=None):
        from . import approval_review
        if any(k in card for k in ('_chat_input', '_batch_input', '_chat_operation', '_chat_committed', '_chat_loop')):
            return {'result': 'refused', 'why': 'authority_changed'}
        if _chat is not None:
            if type(_chat) is not _ChatInput or _chat.request is not card or not _chat.valid(self.host, card):
                return {'result': 'refused', 'why':'authority_changed'}
            card = {**card, 'dest_spec': dict(card['dest_spec'])}
        binding = card
        if _chat is not None:
            versions = [version for _, version in _chat.destination.versions]
            binding = {'verified_phone_cli': card, 'location': _chat.destination.location,
                       'version': versions if len(versions) > 1 else next(iter(versions), 0)}
        callback_entry = None
        callbacks = self.__dict__.setdefault('_review_callbacks', [])
        if card.get('kind') == 'secret' and 'sink' in card:
            sink = card['sink']
            if not callable(sink):
                return {'result': 'failed', 'why': 'invalid_sink'}
            callback_entry = next((entry for entry in callbacks if entry['callback'] is sink), None)
            if callback_entry is None:
                callback_entry = {'callback': sink, 'token': secrets.token_hex(16), 'leases': 0}
                callbacks.append(callback_entry)
            callback_entry['leases'] += 1
            binding = {**card, 'sink': {'private_callback': callback_entry['token']}}
        try:
            operation = approval_review.digest({'card': binding, 'origin': approval_review.snapshot(self.host)}) if card.get('kind') in ('sudo', 'secret') else None
            old = self.review_operations.get(operation) if operation else None
            if old is not None and old.get('review_detached'):
                if old['fut'].done():
                    result = old['fut'].result()
                    return {'result': result.get('result'), 'id': old['id'], 'already_requested': True}
                return {'result': 'questioned', 'id': old['id'], 'not_executed': True}
            pause = asyncio.get_running_loop().create_future()
            worker = asyncio.create_task(self._request_impl(card, gone, on_card, pause, operation, creator_live, _chat))
            self.review_requests.add(worker)
            worker.add_done_callback(self.review_requests.discard)
            try:
                done, _ = await asyncio.wait((worker, pause), return_when=asyncio.FIRST_COMPLETED)
                if worker in done:
                    return await worker
                return {'result': 'questioned', 'id': pause.result(), 'not_executed': True,
                        'detail': 'The card remains pending. Explain in the main thread; do not repeat the operation.'}
            except asyncio.CancelledError:
                worker.cancel()
                raise
        finally:
            if callback_entry is not None:
                callback_entry['leases'] -= 1
            retained = [c.get('sink') for c in self.review_operations.values()]
            # In-flight requests own a lease before their card is registered.
            # Retained operations own identity after request returns Question.
            callbacks[:] = [entry for entry in callbacks if entry['leases']
                            or any(entry['callback'] is live for live in retained)]

    async def _request_impl(self, card, gone, on_card, review_pause, operation, _creator_live=None, _chat=None) -> dict:

        if _creator_live is not None and not _creator_live():
            return {'result': 'refused', 'why': 'authority_changed'}
        if self.host.stopped():
            return {"result": "stopped"}
        native_authority = None
        if '_native_scheduler_nonce' in card:
            native_authority = self.host.__dict__.get('_native_scheduler_plans', {}).get(card['_native_scheduler_nonce'])
            if native_authority is None or getattr(native_authority, 'request_card', None) is not card:
                return {'result':'failed', 'why':'native_authority'}
            native_authority.live()
        from . import provenance
        unattended = provenance.unattended_turn(getattr(self.host, "agent", None))
        # Main/host/external turn labels do not decide tool authority. The
        # controller below still requires its concrete paired signed request.
        if len([c for c in self.cards.values() if not c["fut"].done()]) >= MAX_OPEN:
            return {"result": "busy"}
        if card["kind"] == "sudo" and (left := locked_for(self.st)):
            audit(self.st, None, kind="sudo", result="locked", reason="locked")
            return {"result": "locked", "secs": left}
        if not self.host._approvers():
            audit(self.st, None, kind=card.get("kind"), result="no_device", reason="no_device")
            return {"result": "no_device"}
        same_owner_task = provenance.same_owner_source(getattr(self.host, "agent", None)) or bool(unattended)
        single_use = bool(card.get("_single_use"))
        if (card["kind"] == "sudo" and not single_use and native_authority is None
                and not same_owner_task and (auto := await self.grants.auto(card, gone)) is not None):
            return auto
        if _creator_live is not None and not _creator_live():
            return {'result': 'refused', 'why': 'authority_changed'}
        c = dict(card, id=secrets.token_hex(16), fails=0, fut=asyncio.get_running_loop().create_future())
        if _creator_live and card['kind'] == 'sudo':
            c['_owner_live'] = _creator_live
        if '_switch_job' in c:
            if not self._source_allows(c):
                return {'result':'refused', 'why':'authority_changed'}
            try:
                c['_switch_input'] = await asyncio.to_thread(self._destination_binding, c['dest_spec'])
            except (Refused, OSError):
                return {'result':'refused', 'why':'dest'}
            c['_chat_loop'] = asyncio.get_running_loop()
        if _chat is not None:
            if not _chat.valid(self.host, c):
                return {'result':'refused', 'why':'authority_changed'}
            c['_chat_input'], c['_chat_operation'] = _chat, operation
        elif (c.get('dest_spec') or {}).get('keys'):
            from . import approval_review, approval_special
            owner = approval_review.snapshot(self.host) or {}
            agent = self.host.agent
            if owner.get('verified') is not True or owner.get('suspicious'):
                return {'result': 'refused', 'why': 'secret_source', 'detail': SECRET_SOURCE_DETAIL}
            try:
                c['_batch_input'] = await asyncio.to_thread(self._destination_binding, c['dest_spec'])
            except (Refused, OSError, UnicodeError, approval_special.AuthorityChanged):
                return {'result': 'refused', 'why': 'dest'}
            if self.host.agent is not agent or owner.get('session') != str(self.host.hist.epoch) or self.host.stopped():
                return {'result': 'refused', 'why': 'authority_changed'}
            if sum(not opened['fut'].done() for opened in self.cards.values()) >= MAX_OPEN:
                return {'result': 'busy'}
        if _chat is not None or '_batch_input' in c:
            c['_chat_loop'] = asyncio.get_running_loop()
            for key, limit in (('purpose', 300), ('reason', 300), ('dest', 1100)):
                c[key] = _chat_display(c.get(key), limit)
            if c.get('verify_url'):
                c['verify'] = _chat_verifier(c)
        if c["kind"] in ("sudo", "secret") and native_authority is None and (line := group_trigger_line(self.host)):
            key = "why" if c["kind"] == "sudo" else "purpose"     # 0313-open ruling 5: existing card text names the group
            c[key] = with_group_line(line, c.get(key))
        if native_authority is not None:
            native_authority.card = c
            from .native_scheduler_control import digest as native_digest
            native_authority.card_binding = native_digest({k:c.get(k) for k in ('id','argv','cmd','why','effect','only','_native_scheduler_nonce','_native_scheduler_plan_digest','_native_scheduler_bootstrap_digest')})
        if c["kind"] == "sudo":
            from .elevate_grant import scope_of
            c["scope"] = scope_of(self.host)
            if single_use:
                c["helper"], c["grant"] = [], None
            else:
                c["helper"] = [] if native_authority is not None or not helper_runnable(c["argv"]) else self.helper_devices()
                c["grant"] = None if same_owner_task or native_authority is not None else self.grants.offer(c)
        c["digest"] = shown_digest(c["kind"], shown_fields(c))
        self._arm(c)
        if c['kind'] in ('sudo', 'secret', 'login', 'vshare'):
            from . import approval_special
            if c['kind'] in ('sudo', 'secret'):
                c['review_pause'] = review_pause
            def rotate():
                deadline = c['deadline']
                self._arm(c)
                c['deadline'] = deadline
            tool = {'sudo': 'AdminCommand', 'secret': 'SecretInput', 'login': 'TerminalUnlock', 'vshare': 'PasswordShare'}[c['kind']]
            action = c.get('why') or c.get('purpose') or c.get('name') or ('解锁网页终端' if c['kind'] == 'login' else '允许这台设备使用保存的 Agent J 主机登录密码')
            def finish_review(result):
                if result == 'verification_failed':
                    return self._sudo_verification_failed(c, 'passkey_incomplete')
                outcome = {'outcome': 'denied'} if c['kind'] == 'sudo' and result == 'denied' else {}
                self._finish(c, {'result': result, **outcome})
            approval_special.attach(self.host, c, tool=tool, action=action, fields=shown_fields(c),
                render=lambda session: self.card_msg(c, session), rotate=rotate, finish=finish_review,
                refresh=lambda: c.update(digest=shown_digest(c['kind'], shown_fields(c))),
                visible=lambda session: self._sees(c, session))
            if operation:
                self.review_operations[operation] = c
                while len(self.review_operations) > 64:
                    self.review_operations.pop(next(iter(self.review_operations)))
        self.cards[c["id"]] = c
        self.st.log("elev_card", id=c["id"], kind=c["kind"])
        if c["kind"] == "secret":
            d = c.get("dest_spec") or {}
            from .mail_recovery import card_account
            mail_account = card_account(c)
            remember(self.st, c["id"], {"kind": "secret", "name": c["name"], "result": "pending",
                                        **({"mail_account": mail_account} if mail_account else {}),
                                        "until": int(time.time() + TTL["secret"]),
                                        **({"names": list(d["keys"])} if d.get("keys") else {}),
                                        **({"where": {k: d.get(k) for k in ("mode", "path", "key")}} if d.get("path") else {})})
        if c["kind"] != "login":
            self.host.push_notify("ask")
        only = c.get("only")
        cancelled=False
        self._remind_card(c)
        try:
            delivery = await self._deliver_card(lambda s: self.card_msg(c, s), only, c["id"])
            if c["kind"] == "secret" or on_card is not None:
                # Report actual fan-out, including queued, offline and failed delivery.
                c["delivery_status"] = (
                    "sent" if delivery.get("complete") else
                    "partial" if delivery.get("accepted") and delivery.get("queued") else
                    "failed" if delivery.get("failed") else
                    "queued" if delivery.get("queued") else "unpaired")
                c["delivery_accepted"] = bool(delivery.get("accepted"))
                if c["kind"] == "secret":
                    self.st.log("elev_delivery", id=c["id"], kind="secret", result=c["delivery_status"])
            if on_card is not None:
                try:
                    await on_card(c)
                except Exception as e:
                    from . import bg
                    bg.swallowed(self.st.log, "elev_card_hook_failed", e, why=c["kind"], every=0)
            while True:
                self._remind_card(c)
                waits = [c["fut"]] + ([gone] if gone is not None and not c.get('review_detached') else [])
                left = c["deadline"] - time.monotonic()
                await asyncio.wait(waits, timeout=min(1.0, max(0.0, left)), return_when=asyncio.FIRST_COMPLETED)
                if c["fut"].done():
                    res = c["fut"].result()
                    if res.get("result") == "retry":
                        c["fut"] = asyncio.get_running_loop().create_future()
                        await self._deliver_card(lambda s: self.card_msg(c, s), only, c["id"])
                        continue
                    break
                if gone is not None and gone.done() and not c.get("busy") and not c.get('review_detached'):
                    res = {"result": "gone"}
                    break
                if time.monotonic() >= c["deadline"] and not c.get("busy"):
                    res = {"result": "timeout", **({"offline": True} if not self.host._online_approvers() else {})}
                    break
                if c.get("busy"):
                    res = await c["fut"]
                    if res.get("result") == "retry":
                        c["fut"] = asyncio.get_running_loop().create_future()
                        await self._deliver_card(lambda s: self.card_msg(c, s), only, c["id"])
                        continue
                    break
        except asyncio.CancelledError:
            cancelled=True
            res={"result":"cancelled"}
        finally:
            self.cards.pop(c["id"], None)
            c.pop("priv", None)
        if c.get('review_adapter') is not None:
            c['review_adapter'].ended(res['result'])
        if c["kind"] == "secret" and res.get("result") == "saved" and not res.get("elsewhere") and \
                (res.get("receipt") or {}).get("verify") != "fail":
            self._saved_elsewhere(c, res)
        if not res.get("_logged"):
            audit(self.st, c, result=res["result"], reason=res["result"], channel=self.host.channel)
        res.pop("_logged", None)
        if c["kind"] == "sudo":
            action = {"dismissed": "dismissed", "timeout": "timeout"}
            if res["result"] in action and not (res["result"] == "timeout" and "stdout" in res):
                res["outcome"] = action[res["result"]]
        done_msg = {"t": "elev_done", "id": c["id"], "result": res["result"]}
        if c["kind"] == "sudo" and res.get("outcome") == "verification_failed":
            done_msg["why"] = res["why"]
        if c["kind"] == "sudo" and res.get("code") is not None:
            done_msg["code"] = res["code"]
            if res["result"] == "done" and res["code"] != 0:
                from .report_privacy import stderr_summary
                done_msg["summary"] = await asyncio.to_thread(stderr_summary, res.get("stderr", ""))
        if c["kind"] == "secret" and res.get("receipt"):
            done_msg["verify"] = res["receipt"]["verify"]
        if c["kind"] == "secret" and res.get("result") == "unknown" and res.get("why") in ("new_task", "new_task_during_validation"):
            done_msg["why"] = res["why"]
        if res.get("elsewhere"):
            done_msg["elsewhere"] = 1
        if c["kind"] == "sudo" and res.get("saved"):
            done_msg["saved"] = 1
        if c["kind"] == "secret" and (res.get("key_hint") or (res.get("receipt") or {}).get("key_hint")):
            done_msg["key_hint"] = "short"
        if not only:
            self.completed[c["id"]] = dict(done_msg)
        live, tail = c.get("live"), None
        if live is not None and live.started:
            from .elevate_live import fit, DONE_TAIL
            tail = fit(live.tail[-DONE_TAIL:])
            if c.get("stop_by"):
                done_msg["stop"] = True
        watching = {x.cid for x in self._watchers(c)} if tail is not None else set()
        while len(self.completed) > RESULTS_KEEP:
            self.completed.pop(next(iter(self.completed)))
        if c["kind"] in ("secret", "vshare") and res["result"] == "timeout" and not only:

            self.host.agent_notice(f"这张卡已过期，请让 Agent 重发 · {c['id'][:8]} / This card has expired — ask the Agent to send it again · {c['id'][:8]}")
        if (c["kind"] == "sudo" and res["result"] != "dismissed" and res.get("outcome") != "verification_failed"
                and not (res["result"] == "done" and res.get("code") == 0)):     # #480: success is silent
            labels = {"done": ("执行失败", "failed"), "timeout": ("执行超时", "timed out"), "denied": ("已拒绝", "denied"),
                      "gone": ("已取消", "cancelled"), "stopped": ("已停止", "stopped")}
            zh, en = labels.get(res["result"], ("执行失败", "failed"))
            from .report_privacy import stderr_summary, sudo_notice
            what = (await asyncio.to_thread(stderr_summary, c.get("why") or ""))[:80].replace(" / ", " ／ ")   # the card's "why", redacted
            lang = getattr(self.host, 'lang', 'zh')
            notice = sudo_notice(done_msg, lang, what)
            self.host.agent_notice(notice or (f"管理员命令{zh}（“{what}”）" if what else f"管理员命令{zh} · {c['id'][:8]}") + " / " +
                                   (f'Admin command {en} ("{what}")' if what else f"Admin command {en} · {c['id'][:8]}"))
        await self._deliver_card(lambda s: dict(done_msg, tail=tail) if s.cid in watching else dict(done_msg), only, c["id"])
        if not only:
            approvers = set(self.host._approvers())
            for s in list(self.host.sessions.values()):
                if s.state == "ready" and s.device not in approvers and self.st.is_allowed(s.pub):
                    with contextlib.suppress(OSError, ConnectionError, asyncio.TimeoutError):
                        await self.host.send_app(s, dict(done_msg))
        self.st.log("elev_done", id=c["id"], kind=c["kind"], result=res["result"])
        if c["kind"] == "secret":
            remember(self.st, c["id"], {"result": res["result"], "until": None,
                                        **{k: res[k] for k in ("why", "detail", "receipt", "key_hint") if res.get(k) is not None}})
        res["id"] = c["id"]
        report = getattr(c.get('_chat_input'), 'report', None)
        if report is not None:
            try:
                report.finished(c, res)
            except Exception as e:
                from . import bg
                bg.swallowed(self.st.log, "secret_chat_receipt_failed", e)
        if cancelled:raise asyncio.CancelledError
        return res

    contacts_types = ("ct_list", "ct_save", "ct_card_answer", "mail_fwd", "ct_rm", "ct_export", "ct_import")

    async def on_phone(self, s, obj: dict) -> None:
        if obj.get("t") in browser_authority.PHONE_TYPES:
            self.host._bg(self.creator.on_phone(s, obj), "browser_creator_grant")
            return
        if obj.get("t") == "elev_revoke":
            return await self.grants.on_phone(s, obj)
        if obj.get("t") in ("secret_out_open", "secret_out_decline"):
            return await self.out.on_phone(s, obj)
        if isinstance(obj.get("t"), str) and obj["t"].startswith("login_qr_"):
            task = asyncio.create_task(self.login.on_phone(s, obj))
            self.login.bg.add(task)
            task.add_done_callback(self.login.bg.discard)
            return
        if obj.get("t") in ("help_done", "help_text", "help_cancel"):
            return await self.help.on_phone(s, obj)
        if obj.get("t") in self.contacts_types:
            async def signed_tap():
                live = getattr(self.host, "_paired_live", None)
                if not callable(live):
                    return await self.contacts.on_phone(s, obj)
                with provenance.paired_request(lambda: live(s)):
                    return await self.contacts.on_phone(s, obj)
            task = asyncio.create_task(signed_tap())
            self.contacts.bg.add(task)
            task.add_done_callback(self.contacts.bg.discard)
            return
        rid = obj.get("id")
        c = self.cards.get(rid) if isinstance(rid, str) and _ID.fullmatch(rid) else None
        if obj.get("t") == "elev_stop":
            return await self._stop(s, c, obj)
        if obj.get("t") == "elev_watch":
            return self._watch(s, c, obj)
        if c is None or c["fut"].done() or c.get("busy") or not self._sees(c, s):
            self.st.log("elev_refused", id=rid if isinstance(rid, str) else None, device=s.device, reason="unknown")



            if c is None and isinstance(rid, str) and _ID.fullmatch(rid) and obj.get("t") == "elev_answer":
                end = self.completed.get(rid)
                await self.host.send_app(s, dict(end) if end else {"t": "elev_refused", "id": rid, "why": "gone"})
            return
        if obj.get('ok') is True and (c.get('dest_spec') or {}).get('keys') and (type(obj.get('values_v')) is not int or obj['values_v'] != 2):
            return await self.host.send_app(s, {'t': 'elev_refused', 'id': rid, 'why': 'shape'})
        why = self._check(s, c, obj)
        if why:
            self.st.log("elev_refused", id=rid, device=s.device, reason=why)
            audit(self.st, c, result="refused", reason=why, device=s.device, channel=self.host.channel)


            if (c["kind"] == "sudo" and why in ("passkey_required", "passkey_missing", "passkey_bad")
                    and self.host._paired_live(s)):
                detail = "passkey_rejected" if why == "passkey_bad" else "passkey_missing"
                return self._sudo_verification_failed(c, detail)
            await self.host.send_app(s, {"t": "elev_refused", "id": c["id"], "why": refused_word(why)})
            if why == "unverified_trigger" and (c["kind"] == "secret" or "_owner_live" in c) and not c.get("busy") and self._signed_by(s, c, obj):
                self._finish(c, {"result": "refused", "why": "authority_changed"})
            return
        sk = self.st.sign_key(s.device)
        ok = obj["ok"]
        from . import approval_trace
        approval_trace.receipt(self.st, rid, s.device, "allow" if ok else "deny", 1, "accepted")
        if c["kind"] == "secret":
            self.st.log("elev_delivery", id=c["id"], kind="secret", result="answered")
        ct_sha = hashlib.sha256(wire.unb64u(obj["ct"])).hexdigest() if ok and "ct" in obj else None
        signed = dict(device=s.device, sk=wire.b64u(sk), sig=obj["sig"], n=obj["n"], sig_ts=obj["ts"],
                      decision="allow" if ok else "deny", ct_sha256=ct_sha, channel=self.host.channel,
                      grant_sha256=obj.get("grant") if ok else None,
                      passkey="uv" if ok and self.st.passkey_of_device(s.device) else None)
        if not ok:
            if c.get('review_adapter') is not None:
                c['review_adapter'].denied()
            audit(self.st, c, result="denied", reason="device", **signed)
            outcome = {"outcome": "denied"} if c["kind"] == "sudo" else {}
            return self._finish(c, {"result": "denied", "_logged": True, **outcome})
        c["busy"] = True
        c["want_grant"] = obj.get("grant") if ok else None
        c["started"] = time.monotonic()
        c["cancel"] = threading.Event()
        if c["kind"] == "sudo":
            from .elevate_live import Live
            c["live"], c["wake"] = Live(started="ct" not in obj), asyncio.Event()
            loop, ev = asyncio.get_running_loop(), c["wake"]
            c["live"].wake = lambda: loop.call_soon_threadsafe(ev.set)
        nonce, priv = c["nonce"], c.pop("priv")
        c["nonce"] = None
        task = asyncio.create_task(self._execute(c, s, obj, signed, nonce, priv))
        self.bg.add(task)
        task.add_done_callback(self.bg.discard)

    async def _progress(self, c) -> None:

        live, wake, shown, beat = c.get("live"), c.get("wake"), False, 0.0
        c.setdefault("watch", {})
        c.setdefault("shown_to", set())
        while c.get("busy") and not c["fut"].done():
            if wake is not None:
                wake.clear()
            now = time.monotonic()
            started = live is not None and live.started
            if now >= beat or (started and not shown):
                beat, shown = now + 5, started
                m = {"t": "elev_progress", "id": c["id"], "kind": c["kind"], "state": "running",
                     "elapsed": int(now - c["started"]), "timeout": c.get("timeout", 0)}
                if started:
                    m["phase"] = "started"
                with contextlib.suppress(Exception):
                    await self._to_phones(lambda s: dict(m), c.get("only"))
            if started:
                text, tail = live.take()
                for x in self._watchers(c):
                    new = x.cid not in c["shown_to"]
                    if new or text:
                        c["shown_to"].add(x.cid)
                        with contextlib.suppress(Exception):
                            await self.host.send_app(x, {"t": "elev_out", "id": c["id"], "text": tail if new else text,
                                                         **({"full": True} if new else {})})
                c["shown_to"] &= set(c["watch"])
            if wake is None:
                await asyncio.sleep(5)
                continue
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(wake.wait(), max(.05, beat - time.monotonic()))
            await asyncio.sleep(.3)

    def _watchers(self, c) -> list:

        out = []
        for cid, x in list((c.get("watch") or {}).items()):
            if self.host.sessions.get(cid) is x and x.state == "ready" and self.st.is_allowed(x.pub) and self.st.sign_key(x.device):
                out.append(x)
            else:
                c["watch"].pop(cid, None)
        return out

    def _watch(self, s, c, obj) -> None:

        rid, on = obj.get("id"), obj.get("on")
        if c is None or c["kind"] != "sudo" or not c.get("busy") or c["fut"].done() or not self._sees(c, s) \
                or not isinstance(on, bool):
            self.st.log("elev_refused", id=rid if isinstance(rid, str) else None, device=s.device, reason="watch_unknown")
            return
        from . import controls
        why = controls.check(self.st, self.host.nonces, self.host.channel, s.device, obj, "elev_watch", {"id": c["id"], "on": on})
        if why:
            self.st.log("elev_refused", id=c["id"], device=s.device, reason="watch_" + why)
            return
        c.setdefault("watch", {})
        c.setdefault("shown_to", set())
        if on:
            c["watch"][s.cid] = s
        else:
            c["watch"].pop(s.cid, None)
            c["shown_to"].discard(s.cid)
        self.st.log("elev_watch", id=c["id"], device=s.device, on=on)
        if c.get("wake") is not None:
            c["wake"].set()

    async def _stop(self, s, c, obj) -> None:

        rid = obj.get("id")
        if c is None or c["kind"] != "sudo" or not c.get("busy") or c["fut"].done() or not self._sees(c, s):
            self.st.log("elev_refused", id=rid if isinstance(rid, str) else None, device=s.device, reason="stop_unknown")
            return
        from . import controls
        why = controls.check(self.st, self.host.nonces, self.host.channel, s.device, obj, "elev_stop", {"id": c["id"]})
        if why:
            self.st.log("elev_refused", id=c["id"], device=s.device, reason="stop_" + why)
            return
        c["stop_by"] = s.device
        c["cancel"].set()
        audit(self.st, c, result="stop", reason="device", device=s.device, sk=wire.b64u(self.st.sign_key(s.device)),
              sig=obj["sig"], n=obj["n"], sig_ts=obj["ts"], decision="stop", channel=self.host.channel)

    async def _execute(self, c, s, obj, signed, nonce, priv) -> None:
        from . import approval_special
        progress = asyncio.create_task(self._progress(c))
        worker = asyncio.create_task(self._execute_approved(c, s, obj, signed, nonce, priv))
        try:
            try:
                await asyncio.shield(worker)
            except asyncio.CancelledError:
                c["cancel"].set()

                await worker
                raise
        except approval_special.ChatExpired:
            c['cancel'].set()
            c['busy'] = False
            audit(self.st, c, result='timeout', reason='timeout', **signed)
            self._finish(c, {'result':'timeout', '_logged':True})
        except approval_special.AuthorityChanged as e:
            c['cancel'].set()
            c['busy']=False
            audit(self.st,c,result='unknown',reason='authority_changed',**signed)
            why = e.why if isinstance(e, approval_special.LiveContextMoved) else 'authority_changed'
            self._finish(c,{'result':'unknown','why':why,'_logged':True})
        except Exception:
            c["busy"] = False
            audit(self.st, c, result="failed", reason="execution", **signed)
            self._finish(c, {"result": "failed", "why": "execution", "_logged": True})
        finally:
            progress.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await progress

    async def _execute_approved(self, c, s, obj, signed, nonce, priv) -> None:
        from . import approval_special
        approval_key=wire.unb64u(signed['sk'])
        def ensure_live(*, completed_result=None):
            # Only classify an already-terminated signed stop; this never authorizes work.
            signed_stop = bool(c.get('stop_by') and completed_result is not None
                               and completed_result.get('result') == 'timeout')
            if (c.get('revoked') or self.host.stopped() or (c['cancel'].is_set() and not signed_stop)
                    or self.host.sessions.get(s.cid) is not s or self.st.sign_key(s.device)!=approval_key
                    or not self.st.is_allowed(s.pub) or not self._source_allows(c)):
                raise approval_special.AuthorityChanged()
        c['_approval_execution_guard']=ensure_live
        ensure_live()
        if c.get('revoked') or not self.st.is_allowed(s.pub):
            c['busy']=False
            return self._finish(c, {'result':'denied'})
        if "ct" not in obj:
            if '_native_scheduler_nonce' in c:
                raise approval_special.AuthorityChanged()
            from . import elevate_helper
            req = {"channel": self.host.channel, "device": s.device, "id": c["id"], "n": nonce, "ts": obj["ts"], "sig": obj["sig"],
                   "argv": c["argv"], "why": c["why"], "effect": c.get("effect") or "", "cwd": c["cwd"], "fa": obj.get("fa")}
            if c.get('envelope_sha256'):
                req['envelope_sha256'] = c['envelope_sha256']
            res = await asyncio.to_thread(elevate_helper.run, req, c["timeout"], self.sudo, self.helper_cmd, c["cancel"])
            ensure_live(completed_result=res)
            if c.get("stop_by") and res.get("result") == "timeout":
                res["result"] = "stopped"
            audit(self.st, c, result=res["result"], reason="helper", code=res.get("code"), **signed)
            res["_logged"] = True
            c["busy"] = False
            return self._finish(c, res)
        vault_ans = c["kind"] == "sudo" and obj.get("vault") == 1
        aad = seal_aad(self.host.channel, s.device, c["id"], "vault" if vault_ans else c["kind"], nonce, c["digest"])
        save_prf = kid = None
        try:
            value = open_sealed(priv, wire.unb64u(obj["epk"]), wire.unb64u(obj["ct"]), aad)
            if "pct" in obj:
                ct_sha = hashlib.sha256(wire.unb64u(obj["ct"])).hexdigest()
                try:
                    save_prf = open_sealed(priv, wire.unb64u(obj["pepk"]), wire.unb64u(obj["pct"]), seal_aad(
                        self.host.channel, s.device, c["id"], "vault_save", nonce, c["digest"] + "|" + ct_sha))
                except ValueError:
                    wipe(value)
                    raise
        except ValueError:
            c["busy"] = False
            audit(self.st, c, result="refused", reason="seal", **signed)
            return self._finish(c, {"result": "failed", "why": "seal", "_logged": True})
        vv = (c.get("vv") or {}).get(s.device) or {}
        if vault_ans:
            from . import term_vault
            pk = self.st.passkey_of_device(s.device) or {}
            try:
                got = await asyncio.to_thread(term_vault.unlock, self.st, self.host.channel, s.device, pk.get("id", ""), value,
                                              vv.get("vn"))
            finally:
                wipe(value)
            try:ensure_live()
            except approval_special.AuthorityChanged:
                if got is not None:wipe(got[1])
                wipe(save_prf)
                raise
            if got is None:
                audit(self.st, c, result="verification_failed", reason="vault_unlock_failed", **signed)
                return self._sudo_verification_failed(c, "vault_unlock_failed", _logged=True)
            kid, value = got
        if c.get('revoked') or not self.st.is_allowed(s.pub):
            wipe(value)
            if save_prf is not None: wipe(save_prf)
            c['busy']=False
            return self._finish(c, {'result':'denied'})
        keep = bytearray(value) if c.get("want_grant") and c["kind"] == "sudo" else None
        res = None
        try:
            ensure_live()
            if c["kind"] == "sudo":
                native_authority = self._native_plan(c)
                if '_native_scheduler_nonce' in c:
                    if native_authority is None:
                        raise approval_special.AuthorityChanged()
                    res = await native_authority.execute(self, c, value)
                else:
                    res = await asyncio.to_thread(run_sudo, c["argv"], value, c["cwd"], c["timeout"], self.sudo, c["cancel"],
                                                  c.get("live"))
                ensure_live(completed_result=res)
                why = None
                verified = res.get("prompts") == 1
                if save_prf is not None and res.get("result") == "done" and res.get("prompts") == 0 and vv.get("save"):
                    try:
                        why = await asyncio.to_thread(verify_sudo_password, value, c["cwd"], c["timeout"], self.sudo, c["cancel"])
                    except Exception:
                        why = "verify:error"  # no exception text or validation output reaches receipts/logs
                    ensure_live()
                    verified = why is None
                if save_prf is not None and res.get("result") == "done" and verified and vv.get("save"):
                    from . import term_vault
                    pk = self.st.passkey_of_device(s.device)
                    why = "revoked" if c.get("revoked") or c["cancel"].is_set() or not self.st.is_allowed(s.pub) else \
                        "no_passkey" if not pk else "temporary" if self._temporary(s.device) else None
                    if why is None:
                        p1, p2 = term_vault.split_prf(save_prf)
                        try:
                            try:
                                await asyncio.to_thread(term_vault.create, self.st, self.host.channel, s.device, pk["id"],
                                                        "prf", vv["save"], value, p1)
                                ensure_live()
                                res["saved"] = 1
                            except (OSError, ValueError) as e:
                                why = "store:" + type(e).__name__
                        finally:
                            wipe(p1)
                            wipe(p2)
                elif save_prf is not None and res.get("result") == "done":
                    why = why or ("unverified" if not verified else "no_salt")
                if why:
                    self.st.log("vault_save", id=c["id"], device=s.device, result="not_saved", why=why)
            elif c["kind"] == "vshare":
                res = await asyncio.to_thread(c["sink"], value, s.device, vv.get("vn"))
                ensure_live()
            else:
                res = await asyncio.to_thread(self._save, c, value)
                if _write_binding(c) is not None and c.get('_chat_committed'):
                    # Cancellation after the atomic replacement cannot undo it. Further work still needs live authority.
                    try:
                        ensure_live()
                    except approval_special.AuthorityChanged:
                        pass
                    else:
                        if res.get("result") == "saved":
                            await self._reload_saved_env(c, res)
                else:
                    ensure_live()
                    if res.get("result") == "saved":
                        await self._reload_saved_env(c, res)
                        ensure_live()
        except approval_special.AuthorityChanged:
            wipe(keep)
            keep=None
            raise
        finally:
            wipe(value)
            wipe(save_prf)
            if keep is not None and ((res or {}).get("result") != "done" or res.get("prompts") != 1):

                wipe(keep)
                keep = None
        if c.get("live") is not None:
            c["live"].close()
        if c.get("stop_by") and res.get("result") == "timeout":
            res["result"] = "stopped"
        if keep is not None:
            self.grants.create(c, s.device, wire.unb64u(signed["sk"]), keep)
        if c["kind"] == "login" and res.get("result") in ("retry", "locked", "bad_password"):
            c["fails"] += 1
            audit(self.st, c, result="bad_password", reason="device", **signed)
            c["busy"] = False
            if res["result"] == "retry" and c["fails"] < TRIES:
                self._arm(c)
                return self._finish(c, {"result": "retry"})
            return self._finish(c, {**res, "result": "locked" if res["result"] == "locked" else "bad_password", "_logged": True})
        if c["kind"] == "sudo" and res["result"] == "bad_password":
            if vault_ans and res.get("wrong"):
                from . import term_vault
                await asyncio.to_thread(term_vault.kill_kid, self.st, kid)
                with contextlib.suppress(Exception):
                    self.host.term_desk._prefs()
                why = "saved_password_rejected"
            else:
                why = "password_rejected" if res.get("wrong") else "sudo_authentication"
            lock = note_password(self.st, False) if not vault_ans else 0
            audit(self.st, c, result="bad_password", reason=why, **signed)
            return self._sudo_verification_failed(c, why, result="locked" if lock else "bad_password",
                                                  _logged=True, **({"secs": lock} if lock else {}))
        if c["kind"] == "sudo" and res["result"] == "done" and res.get("prompts") == 1:
            note_password(self.st, True)
        if res.get("saved"):
            with contextlib.suppress(Exception):
                self.host.term_desk._prefs()
        audit(self.st, c, result=res["result"], reason="vault" if vault_ans else "device", code=res.get("code"),
              verify=(res.get("receipt") or {}).get("verify"), **signed)
        res["_logged"] = True
        c["busy"] = False
        self._finish(c, res)

    def _signed_by(self, s, c: dict, obj: dict) -> bool:
        """Security review S3: only an answer this paired device really signed (current nonce) may retire a card."""
        try:
            ok, sk = obj.get("ok"), self.st.sign_key(s.device)
            if not isinstance(ok, bool) or not sk or obj.get("n") != c["nonce"] or type(obj.get("ts")) is not int:
                return False
            ct_sha = hashlib.sha256(wire.unb64u(obj["ct"])).hexdigest() if ok and "ct" in obj else None
            msg = signed_message(self.host.channel, s.device, c["id"], c["kind"], "allow" if ok else "deny", obj["n"],
                                 obj["ts"], c["digest"], ct_sha, obj.get("grant"))
            Ed25519PublicKey.from_public_bytes(sk).verify(wire.unb64u(obj.get("sig") or ""), msg)
            return True
        except (InvalidSignature, ValueError, TypeError, KeyError):
            return False

    def _check(self, s, c: dict, obj: dict) -> str | None:
        from . import approval_special
        if obj.get('ok') is True and not self._source_allows(c):
            return 'unverified_trigger'
        if not approval_special.pending(c) and obj.get('ok') is not False:
            return 'questioned'
        ok, n, ts, sig = obj.get("ok"), obj.get("n"), obj.get("ts"), obj.get("sig")
        if not isinstance(ok, bool) or not isinstance(n, str) or not isinstance(sig, str) or len(sig) > 100 \
                or type(ts) is not int:
            return "shape"
        if ok and "ct" not in obj and "epk" not in obj:
            if c["kind"] != "sudo" or interpreter_command(c["argv"]) or s.device not in (c.get("helper") or []):
                return "shape"
        elif ok and (not isinstance(obj.get("epk"), str) or not isinstance(obj.get("ct"), str) or len(obj["ct"]) > 12000):
            return "shape"
        if "grant" in obj and not (ok and "ct" in obj and c.get("grant") and obj["grant"] == c["grant"]["h"]):
            return "shape"
        pk = self.st.passkey_of_device(s.device)
        if c.get("_single_use") and any(key in obj for key in ("vault", "pct", "pepk")):
            return "shape"
        if "vault" in obj and not (obj["vault"] == 1 and ok and c["kind"] == "sudo" and "ct" in obj and "pct" not in obj
                                   and pk and "fa" in obj and self._vault_has(c, s.device)):
            return "shape"
        if ("pct" in obj or "pepk" in obj) and not (ok and c["kind"] == "sudo" and "ct" in obj and "vault" not in obj and pk
                                                    and isinstance(obj.get("pct"), str) and isinstance(obj.get("pepk"), str)
                                                    and len(obj["pct"]) <= 2000 and not self._temporary(s.device)):
            return "shape"
        if c["kind"] == "vshare" and ok and not self._vault_has(c, s.device):
            return "shape"
        if time.monotonic() > c["deadline"]:
            return "late"
        if abs(time.time() * 1000 - ts) > TS_SKEW_MS:
            return "stale"
        if n != c["nonce"]:
            return "replay"
        sk = self.st.sign_key(s.device)
        if not sk:
            return "no_key"
        try:
            sigb = wire.unb64u(sig)
            ct_sha = hashlib.sha256(wire.unb64u(obj["ct"])).hexdigest() if ok and "ct" in obj else None
            if ok and "ct" in obj:
                wire.unb64u(obj["epk"])
            save = hashlib.sha256(wire.unb64u(obj["pct"])).hexdigest() if ok and "pct" in obj else None
            msg = signed_message(self.host.channel, s.device, c["id"], c["kind"], "allow" if ok else "deny", n, ts,
                                 c["digest"], ct_sha, obj.get("grant"), save)
            try:
                Ed25519PublicKey.from_public_bytes(sk).verify(sigb, msg)
            except InvalidSignature:
                if save is None:
                    raise
                Ed25519PublicKey.from_public_bytes(sk).verify(sigb, signed_message(
                    self.host.channel, s.device, c["id"], c["kind"], "allow", n, ts, c["digest"], ct_sha, obj.get("grant")))
                return "shape"
        except (InvalidSignature, ValueError):
            return "bad_signature"
        if ok and c["kind"] == "sudo" and "ct" in obj and "vault" not in obj and "pct" not in obj and "fa" not in obj:
            return None
        if ok and c["kind"] == "secret" and c.get("button_only") and "fa" not in obj:
            return None

        why = self._check_passkey(s, c, obj) if ok else None
        if why:
            from . import approval_trace
            approval_trace.receipt(self.st, c["id"], s.device, "allow", 1, "refused")
        return why

    def _check_passkey(self, s, c: dict, obj: dict) -> str | None:

        pk = self.st.passkey_of_device(s.device)
        if not pk:
            return "passkey_required"
        if "fa" not in obj:
            return "passkey_missing"
        try:
            f = passkey.approval_fields(obj["fa"])
            if f["id"] != pk["id"]:
                raise passkey.PasskeyError("bad", "credential")
            ch = passkey.elevate_challenge(self.host.channel, s.device, c["id"], c["kind"], obj["n"], c["digest"])
            count = passkey.verify_assertion(pk, f, ch)
        except (passkey.PasskeyError, ValueError) as e:
            self.st.log("elev_passkey", id=c["id"], device=s.device, reason=getattr(e, "detail", "bad"))
            return "passkey_bad"
        self.st.passkey_count(s.device, pk["id"], count)
        return None

    def _admin_open(self) -> dict:
        from .cli import spawn_admin_open
        old = getattr(self, "_admin_page", None)
        if old is not None and old.poll() is None:
            old.terminate()
            with contextlib.suppress(Exception):
                old.wait(5)
        ev, self._admin_page = spawn_admin_open(0)
        self.st.log("admin_open", trigger="agent", result=ev["ev"])
        return {"ev": ev["ev"], "port": ev.get("port")}

    async def _reload_saved_env(self, card: dict, result: dict) -> None:

        from . import service
        dest = card.get("dest_spec") or {}
        managed = os.environ.get("AGENTJ_SERVICE_ENV_FILE") or service.env_file(service.name())
        if dest.get("mode") != "env" or pathlib.Path(dest.get("path", "")).resolve() != pathlib.Path(managed).resolve():
            return
        try:
            changed = await asyncio.to_thread(service.reload_service_env, self.host.preferences)
            self.host._reload_runtime(bool(changed))
            if changed and self.host.telegram is not None:
                self.host.telegram.bot_id = None
            result["receipt"]["env_reloaded"] = True
        except service.ServiceError:
            result["receipt"]["env_reloaded"] = False
            self.st.log("secret_env_reload", result="failed")

    def _save(self, c: dict, value: bytearray) -> dict:
        from . import approval_special
        pins = _pins_live_context(c) or _pins_sink_write(c)
        def ensure_source(validated=False):
            if pins and not self._source_allows(c):
                raise approval_special.LiveContextMoved(validated)   # N4b: typed reason, never 「主机没有收下」
            if c.get('review_adapter') is not None:
                guard=c.get('_approval_execution_guard')
                if not callable(guard):raise approval_special.AuthorityChanged()
                guard()
            if not self._source_allows(c):raise approval_special.AuthorityChanged()
            chat = c.get('_chat_input')
            if c.get('_switch_input') is not None and time.monotonic() >= c['deadline']:
                raise approval_special.AuthorityChanged()
            if (chat is not None or '_batch_input' in c) and time.monotonic() >= min(c['deadline'], c['review_adapter'].deadline):
                raise approval_special.ChatExpired()
        ensure_source()
        if len(value) > MAX_VALUE:
            return {"result": "failed", "why": "value"}
        if callable(c.get("sink")):
            gate_calls = []

            def gate(validated=True):
                gate_calls.append(bool(validated))
                ensure_source(bool(validated))
            token = _SINK_WRITE_GATE.set(gate)
            try:
                res = c["sink"](value)
            except approval_special.AuthorityChanged:
                raise
            except Exception:
                return {"result": "failed", "why": "io"}
            finally:
                _SINK_WRITE_GATE.reset(token)
            if pins and is_validating_sink(c["sink"]) and not gate_calls \
                    and isinstance(res, dict) and res.get("result") == "saved":
                # fail closed: the pin was never re-checked (the gate ran in another context or not at all) — never a
                # 「已保存」 receipt for a write the owner's pinned authority did not cover. Name only, never the value.
                self.st.log("secret_sink_gate_skipped", name=str(c.get("name") or "")[:64])
                raise approval_special.AuthorityChanged()
            return res
        verified = None
        if c.get('verify_before_write'):
            verified = verify_secret(c, value)
            if verified.get('verify') != 'ok':
                return {'result': 'failed', 'why': 'verify', 'detail': verified.get('detail', ''), **_key_hint(c, value)}
        ensure_source(verified is not None)
        try:
            spec = c['dest_spec']
            # Serialise all env merges with pinned card writes. Verification runs outside this lock.
            merging = spec['mode'] == 'env'
            with (self.st.file_lock('chat-env-write') if merging else contextlib.nullcontext()):
                if _write_binding(c) is not None:
                    _write_chat_secret(c, value, lambda: ensure_source(verified is not None), self.st)
                else:
                    ensure_source(verified is not None)
                    write_secret(spec, value)
                    if merging and (key := self._chat_env_keys.get((spec['path'], spec['key']))):
                        key.version += 1
        except Refused as e:
            return {"result": "failed", "why": e.why, "detail": e.detail}
        except OSError:
            if c.get("_chat_committed"):
                return {"result": "unknown", "why": "persistence_unconfirmed"}
            return {"result": "failed", "why": "io"}
        if keys := (c.get('dest_spec') or {}).get('keys'):
            return {'result': 'saved', 'receipt': {'name': c['name'], 'names': list(keys), 'dest': c['dest'], 'verify': 'skipped'}}
        receipt = {"name": c["name"], "dest": c["dest"], "length": len(value), "fingerprint": fingerprint(value)}
        if c.get('_chat_input') is not None and c.get('verify_url'):
            # .34 CLI: an optional HTTP check reports on an already-stored value. A cancelled/stale
            # approval cannot start this separate external action after its destination commit.
            try:
                ensure_source()
            except approval_special.AuthorityChanged:
                verified = {'verify': 'skipped', 'detail': 'authority_changed'}
            else:
                try:
                    verified = verify_secret(c, value)
                except Exception:
                    # Storage already committed. Optional transport failures cannot erase that fact
                    # or expose an exception containing the request target or submitted value.
                    verified = {'verify': 'fail', 'detail': 'network'}
        receipt.update(verified or verify_secret(c, value))
        if receipt.get("verify") == "fail":
            receipt.update(_key_hint(c, value))
        return {"result": "saved", "receipt": receipt}

    async def result_of(self, req: dict) -> dict:

        rid = req.get("id")
        if rid in (None, ""):
            rows = sorted(read_results(self.st).values(), key=lambda r: r.get("at", 0))[-10:]
            return {"result": "list", "items": [{k: v for k, v in r.items() if k != "where"} for r in rows]}
        if not isinstance(rid, str) or not _ID.fullmatch(rid):
            return {"result": "refused", "why": "shape", "detail": "id: 32 hex characters (printed by the first command)"}
        wait = req.get("wait")
        stop_at = time.monotonic() + (min(float(wait), TTL["secret"] + 30) if isinstance(wait, (int, float))
                                      and not isinstance(wait, bool) else TTL["secret"] + 30)
        self.secret_waiters[rid] = self.secret_waiters.get(rid, 0) + 1
        try:
            while True:
                r = read_results(self.st).get(rid)
                if r is None:
                    return {"result": "unknown", "id": rid}
                if r.get("result") != "pending" or not req.get("wait") or time.monotonic() > stop_at:
                    out = dict(r)
                    out.pop("where", None)
                    if out.get("result") == "pending" and out.get("until"):
                        out["secs"] = max(0, int(out["until"] - time.time()))
                    return out
                await asyncio.sleep(0.5)
        finally:
            self.secret_waiters[rid] -= 1
            if self.secret_waiters[rid] <= 0:
                self.secret_waiters.pop(rid, None)

    async def status_of(self, req: dict) -> dict:

        name = req.get("name")
        if not isinstance(name, str) or not NAME_RE.fullmatch(name):
            return {"result": "refused", "why": "shape", "detail": "name: a variable name like ELEVENLABS_API_KEY"}
        spec = None
        if req.get("dest"):
            cwd = req.get("cwd") if isinstance(req.get("cwd"), str) else None
            try:
                spec = parse_dest(req["dest"], name, cwd, self.st.root)
            except Refused as e:
                return {"result": "refused", "why": e.why, "detail": e.detail}
        rows = sorted((r for r in read_results(self.st).values()
                       if r.get("kind") == "secret" and (r.get("name") == name or name in (r.get("names") or []))),
                      key=lambda r: r.get("at", 0))
        saved = next((r for r in reversed(rows) if r.get("result") == "saved"), None)
        now = time.time()
        pending = next((r for r in reversed(rows) if r.get("result") == "pending" and (r.get("until") or 0) > now), None)
        out = {"result": "status", "name": name, "status": "missing"}
        where = spec or (saved or {}).get("where")
        if where and saved and name in (saved.get('names') or []) and spec is None:
            where = {**where, 'key': name}
        there = await asyncio.to_thread(dest_has_value, where) if isinstance(where, dict) else None
        if there or (there is None and saved is not None):
            out["status"] = "saved"
            if saved is not None:
                out.update(at=saved.get("at"), id=saved.get("id"),
                           **{k: v for k, v in (saved.get("receipt") or {}).items() if k in ("dest", "verify")})
            elif spec is not None:
                out["dest"] = spec["show"]
        elif pending is not None:
            out.update(status="pending", id=pending.get("id"), secs=max(0, int(pending["until"] - now)))
        elif saved is not None:
            out["gone_from_dest"] = True
        if pending is not None and out["status"] == "saved":
            out["pending_id"] = pending.get("id")
        return out

    def _last_check_failed(self, name: str) -> bool:

        rows = [r for r in read_results(self.st).values()
                if r.get("kind") == "secret" and r.get("name") == name and r.get("result") == "saved"]
        last = max(rows, key=lambda r: r.get("at", 0), default=None)
        return bool(last) and (last.get("receipt") or {}).get("verify") == "fail"

    def _secret_settled(self, task: asyncio.Future) -> None:

        if task.cancelled() or task.exception() is not None:
            return
        res = task.result()
        rid = res.get("id")
        h = self.host
        if not rid or self.secret_waiters.get(rid) or res.get("result") not in ("saved", "denied", "timeout", "failed") \
                or getattr(h, "agent", None) is None:
            return
        from .compose import Send
        from .provenance import system
        try:
            h.agent.submit(Send("agentj-secret", rid, 0, text=secret_notice(res, getattr(h, "lang", "zh")), by="Agent J",
                                source=system()))
            self.st.log("secret_handover", id=rid, result=res["result"])
        except Exception as e:
            from . import bg
            bg.swallowed(self.st.log, "secret_handover_failed", e, every=0)

    async def _p115(self, req: dict) -> dict:
        if req["t"] == "google_api":            # #436: a connected purpose's calls; uploads / sends raise the owner's card
            from . import google_api
            res = await google_api.serve(self.host, self.st, req)
            self.st.log("google_cli", result=req.get("op") if req.get("op") in google_api.OPS else "shape")
            return res
        if req["t"] == "google":
            from . import google
            bad = google.request_shape(req)
            if bad:
                return {"ok": False, "why": "shape", "detail": bad}
            if req["op"] in ("connect", "disconnect", "install", "on", "off"):
                from .google_api import refusal
                no = refusal(getattr(self.host, "agent", None), op=req["op"], inp=req)
                if no:
                    self.st.log("google_cli", result=no["why"])
                    return no
            try:
                res = await asyncio.to_thread(google.execute, req["op"], self.st, None, req)
            except google.GoogleError as e:
                return {"ok": False, "why": e.reason, "detail": e.detail}
            self.st.log("google_cli", result=req["op"])
            return res
        from . import first_run
        op, item = req.get("op"), req.get("item")
        if op not in ("status", "resume", "check", "close", "open") or (item is not None and item not in first_run.BY_ID):
            return {"ok": False, "why": "shape", "detail": "op: status | resume | check | close | open; item: a checklist id"}
        serve = self.host.setup_serve() if hasattr(self.host, "setup_serve") else None
        try:
            if op == "status":
                res = await asyncio.to_thread(first_run.status_, self.st)
            elif op == "resume":
                res = await asyncio.to_thread(first_run.resume, self.st, serve)
            elif op == "close":
                res = await asyncio.to_thread(first_run.close, self.st)
            elif op == "open":
                res = await asyncio.to_thread(first_run.reopen, self.st)
            else:
                res = await asyncio.to_thread(first_run.check, self.st, [item] if item else None, serve, None, bool(item))
        except first_run.SetupError as e:
            return {"ok": False, "why": e.reason}
        if op in ("resume", "open") and res.get("ok") and res.get("revision") and hasattr(self.host, "push_setup"):
            self.host.push_setup(res, show=True)
            res = {**res, "card": "sent"}
        if op == "close" and res.get("revision") and hasattr(self.host, "push_setup"):
            self.host.push_setup(res, show=False)
        return res

    async def _p131_offer(self) -> None:

        from . import first_run
        if not hasattr(self.host, "push_setup"):
            return
        try:
            if await asyncio.to_thread(first_run.read, self.st) is None:
                return
            res = await asyncio.to_thread(first_run.check, self.st, ["browser"], self.host.setup_serve())
        except (first_run.SetupError, OSError):
            return
        self.host.push_setup(res, show=True)


    async def _existing_secret_names(self, card, req):
        spec = card["dest_spec"]
        if req.get("replace") is True:
            return []
        keys = tuple(k for k in _dest_keys(spec) if not self._last_check_failed(k if spec.get("keys") else card["name"]))
        existing = await asyncio.to_thread(lambda: [k for k in keys if dest_has_value({**spec, "key": k})])
        if existing and len(existing) != len(_dest_keys(spec)):
            raise Refused("replace_required", "some keys are already set; request only missing keys or use --replace")
        return existing

    async def _chat_secret(self, agent, origin, card):
        from . import approval_special, chat_secret_report

        report = chat_secret_report.Receipt(self.host, (agent, origin))
        _chat_http_target(card)
        try:
            destination = await asyncio.to_thread(self._destination_binding, card["dest_spec"])
        except (OSError, UnicodeError, approval_special.AuthorityChanged):
            raise Refused("dest", "the destination is unavailable or changed") from None
        return _ChatInput(card, agent, str(origin["session"]), origin["message_id"], _chat_target(card), destination, report), report

    async def native_secret_request(self, req, agent, origin, live, published, proven=True):
        """A completed current native main call, or an R-0084 queue ticket (proven=False: a strict, turn-bound card)."""
        from . import approval_review, card_turn

        if not live():
            return
        token = None
        try:
            with approval_review.origin_scope(origin):
                token = card_turn.verified(self.host, approval_review.ORIGIN.get()) if proven else None
                card = norm_secret(req, self.st.root)
                card["reason"] = card["purpose"]
                if await self._existing_secret_names(card, req):
                    result = {"result": "already_saved"}
                else:
                    chat, report = await self._chat_secret(agent, origin, card)
                    async def sent(_card):
                        report.detach()
                        if not published.done():
                            published.set_result(None)
                    result = await self._request_scoped(card, None, sent, live, _chat=chat)
                    if report.detached:
                        return  # Receipt owns the outcome notification after the card was delivered.
        except Refused as exc:
            result = {"result": "refused", "why": exc.why}
        finally:
            if token is not None:
                card_turn.VERIFIED.reset(token)
        if live():
            self.host.agent_notice("SECRET_REQUEST_RESULT: " + json.dumps(result))

    async def _secret_refused(self, peer, chat_proof, fallback_proof, req=None):
        """R-0084: the refusal receipt. Only a background-overlap refusal outside a concurrent child may queue."""
        from . import secret_queue
        agent = self.host.agent
        send = getattr(agent, "cur_send", None)
        res = _secret_source_result(agent, chat_proof, fallback_proof)
        if req is not None and res.get("reason_code"):
            queue = self.__dict__.get("secret_queue") or self.__dict__.setdefault("secret_queue", secret_queue.Queue(self))
            res = await queue.offer(req, peer, res)
        if res.get("queue") != "queued":
            with contextlib.suppress(Exception):
                await asyncio.to_thread(secret_queue.bind_refusal, self.host, peer, res.get("reason_code") or res["why"])
            if (getattr(agent, "offer_turn_repair", None) and agent.cur_send is send
                    and self.host.agent is agent):
                agent.offer_turn_repair()
        return res

    def _single_use_sudo(self, agent, send, card):
        """A live application connection can ask for one signed decision, never reuse one."""
        from . import application_ingress, approval_material, card_turn
        frame = application_ingress.current(self.host)
        if frame is None or send is None or self.host.agent is not agent or getattr(agent, 'cur_send', None) is not send:
            raise Refused("application_ingress_unverified", application_ingress.unverified_detail())

        revoked = card_turn.revocations(self.host)
        binding = application_ingress._session_binding(self.host, agent)
        epoch = self.host.hist.epoch

        def live():
            return (self.host.agent is agent and getattr(agent, 'cur_send', None) is send
                    and self.host.hist.epoch == epoch
                    and application_ingress._session_binding(self.host, agent) == binding
                    and getattr(send, 'state', None) not in ('cancelled', 'failed')
                    and card_turn.revocations(self.host) == revoked
                    and approval_material.feedback_pairing_live(self.host, send))

        if not live():
            raise Refused("authority_changed", MSG["authority_changed"])
        card['_single_use'] = True
        return live

    async def on_client(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        gone = asyncio.get_running_loop().create_future()
        watch = None
        peer = None
        origin_token = verified_token = None
        app_scope = None
        chat_source = None
        chat_proof = fallback_proof = 'not_checked'
        uid = None
        try:
            sock = w.get_extra_info("socket")
            if sock is not None and hasattr(socket, "SO_PEERCRED"):
                peer, uid, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
                if uid != os.getuid():
                    w.close()
                    return
            line = await asyncio.wait_for(r.readline(), 10)
            req = json.loads(line)
            from . import application_ingress
            if peer is None and sys.platform == 'darwin':
                from .core.process_evidence import peer_pid, peer_uid
                peer = peer_pid(w)
                uid = peer_uid(w.get_extra_info('socket'))   # #0302 kernel LOCAL_PEERCRED
            if (isinstance(req, dict) and req.get("t") == "browser_login" and login_cli.spec(req.get("site"))
                    and not self.login.cli_requests.begin_preauth(peer if uid == os.getuid() else None)):
                w.write(b'{"result":"failed","reason":"rate_limited"}\n')
                await w.drain()
                w.close()
                return
            op = req.get("t") if isinstance(req, dict) else None
            payment = op == "policy_cli" and req.get("action") == "payment"
            fetch = op == "files" and req.get("op") == "fetch"
            owner_card = payment or fetch or op == "sudo"
            agent = self.host.agent if owner_card else None
            send = getattr(agent, "cur_send", None)
            if owner_card and uid == os.getuid():
                from . import approval_material
                await approval_material.observe_phone_delivery(self.host, peer)
            app_scope = application_ingress.native(self.host, w, line, peer, uid)
            app_scope.__enter__()
            if owner_card or op in ("secret", "secret_out", "fn", "secret_run"):
                from . import bounded_plan, approval_review, provenance, ctl_auth
                if peer is None and sys.platform == "darwin":
                    from .core.process_evidence import peer_pid
                    peer = peer_pid(w)
                if req['t'] in ('secret', 'secret_out') and uid == os.getuid():
                    from . import approval_material
                    await approval_material.observe_phone_delivery(self.host, peer)
                if req['t'] == 'secret' and uid == os.getuid():
                    from . import approval_material
                    chat_source, chat_proof = await asyncio.to_thread(
                        approval_material.probe_secret_source, approval_material.verified_secret_chat, self.host, peer)
                if owner_card and uid != os.getuid():
                    if op == "sudo":
                        raise Refused("application_ingress_unverified", application_ingress.unverified_detail())
                    raise Refused("group_source")
                if owner_card and send is not None:
                    if provenance.turn_source(agent) == provenance.phone():
                        proof = await asyncio.to_thread(approval_material.verified_secret_chat, self.host, peer)
                        incoming_origin = proof[1] if proof and proof[0] is agent else None
                    else:
                        incoming_origin = await asyncio.to_thread(approval_material.secret_request_origin, self.host, peer)
                elif req['t'] == 'secret_out' and uid == os.getuid():
                    incoming_origin = await asyncio.to_thread(approval_material.pickup_caller_origin, self.host, peer)
                elif chat_source:
                    incoming_origin = chat_source[1]
                elif req['t'] == 'secret' and uid == os.getuid():
                    incoming_origin, fallback_proof = await asyncio.to_thread(
                        approval_material.probe_secret_source, approval_material.secret_request_origin, self.host, peer)
                else:
                    incoming_origin = await asyncio.to_thread(bounded_plan.caller_origin, self.host, peer)
                from . import card_turn
                if op not in ('secret_out', 'sudo'):
                    verified_token = card_turn.verified(self.host, incoming_origin)
                agent_pids = self.host._agent_pids()
                caller = ctl_auth.refusal(peer, os.getpid(), agent_pids) if incoming_origin is None else None
                if incoming_origin is None and caller is None and ctl_auth.has_tty(peer) and not (owner_card and send is not None):
                    turn = self.host.hist_add({"k": "host", "name": "Agent J 主机", "text": "本人在本机终端发起这项受控操作。"}, "", "done")
                    incoming_origin = approval_review.remember(self.host, turn, provenance.terminal())
                if owner_card:
                    roster = getattr(agent, 'claude_children', None)
                    # Recheck the original issuer even if another turn starts while the signed card waits.
                    def owner_live():
                        return (self.host.agent is agent and (send is None or
                                (getattr(send, 'state', None) not in ('cancelled', 'failed') and incoming_origin == getattr(send, 'approval_origin', None)
                                 and provenance.owner_intent(getattr(send, 'source', None), send)
                                 and approval_material.feedback_pairing_live(self.host, send))))
                    valid = (owner_live() and send is getattr(agent, 'cur_send', None)
                             and card_turn.owner_source(incoming_origin) and application_ingress.allowed(self.host)
                             and provenance.owner_speaking(agent) and not getattr(agent, 'peer_low', False)
                             and (not roster or roster.live() and roster.send is send and not roster.notice))
                    if op == 'sudo':
                        sudo_card = norm_sudo(req)
                        # Owner proof controls existing grant eligibility, not permission to ask.
                        if valid:
                            verified_token = card_turn.verified(self.host, incoming_origin)
                        elif not (peer == os.getpid() and send is None and provenance.turn_source(agent) == provenance.terminal()
                                  and not provenance.untrusted_turn(agent)):
                            owner_live = self._single_use_sudo(agent, send, sudo_card)
                            incoming_origin = await asyncio.to_thread(approval_material.sudo_display_origin, self.host, peer, send)
                    elif not valid:
                        if send and provenance.owner_intent(getattr(send, 'source', None), send) and application_ingress.tainted(self.host):
                            self.host._renew_own_claude = getattr(agent, 'proc', None)
                        if not payment:
                            raise Refused("group_source")
                origin_token = approval_review.ORIGIN.set(incoming_origin or {})
            if op in ("busy_native", "busy_list"):
                from . import busy_native
                res = await busy_native.fenced_request(self.host, req, peer, uid)
                w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") == "fn":
                from . import functions
                res = await functions.handle(self.host, req, peer=peer)
                w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") in ("secret_run", "secret_runs"):
                from . import secret_run      # 0313: a script uses a saved secret by name (first use: one Face ID card)

                def emit(ev, w=w):
                    w.write((json.dumps({"t": "card", **ev}) + "\n").encode())
                res = ({"ok": False, "status": "refused", "error": "peer_unverified", "started": False} if peer is None else
                       await secret_run.handle(self.host, req, emit, peer) if req["t"] == "secret_run" else
                       await secret_run.query(self.host, req))
                w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") == "keep_awake":
                from . import keep_awake
                if req.get("action") not in ("status", "on", "off") or req.get("power") not in ("ac", "battery", "all") or type(req.get("dry_run")) is not bool \
                        or type(req.get("lid", False)) is not bool:
                    raise Refused("shape", "keep_awake: fixed action/power and boolean dry_run / lid")


                res = await asyncio.to_thread(keep_awake.execute, req["action"], req["power"], req["dry_run"], self.st,
                                              req.get("lid", False))
                w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") == "browser":
                from . import browser

                action = req.get("action")
                if action == "connect":
                    res = await self.host.browser_profile.connect()
                else:
                    res = await asyncio.to_thread(browser.execute, req, self.st)
                if action == "disable" and res.get("ok"):
                    self.host.browser_profile.close("disabled")
                if action != "connect" and res.get("result") in ("confirm_on_phone", "existing_found"):
                    await self._p131_offer()
                w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") in ("google", "google_api", "setup"):


                res = await self._p115(req)
                w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") == "harness_default":   # vr-1213: owner turn writes, others get a card
                from . import harness_defaults
                await self.host._ctl_send(w, await harness_defaults.handle(self.host, req, peer if uid == os.getuid() else None))
                w.close()
                return
            if isinstance(req, dict) and req.get("t") == "tts_voice":
                from . import tts_voice_cli
                await self.host._ctl_send(w, await tts_voice_cli.handle(self.host, req))
                w.close()
                return
            if isinstance(req, dict) and req.get("t") == "privacy_check":
                from . import privacy_host
                res = await privacy_host.handle(self.host, req, peer_pid=peer if uid == os.getuid() else None)
                w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") in ("report_local", "report_workflow_r15"):
                from . import report_host, report_local
                args = req.get("args")
                if peer is None or uid != os.getuid():
                    res = report_host.failure("peer_unverified")
                elif isinstance(args, list) and report_local.workflow_r15(args):
                    check = report_host.workflow_caller(self.host, peer, uid)
                    res = await asyncio.to_thread(report_host.execute, req, workflow_check=check)
                    if (req['t'] == 'report_workflow_r15' and res.get('code') == 'authorization_source_refused'
                            and application_ingress.allowed(self.host)):
                        # An ordinary caller keeps the existing package approval path.
                        res = {'ok': False, 'code': 'use_existing_approval'}
                else:
                    res = await asyncio.to_thread(report_host.execute, req)
                w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") == "host_diagnostics":
                from . import host_diagnostics, approval_level, provenance, approval_material, privacy_host
                op = req.get("op")
                why = host_diagnostics.caller_refusal(req, sock, self.host)
                if op in host_diagnostics.SUPPORT_SUBMISSIONS:
                    from .support import owner_preview
                    res = await asyncio.to_thread(host_diagnostics.execute, self.st, req,
                                                  _confirm=owner_preview(self.host, asyncio.get_running_loop()))
                elif why:
                    res = host_diagnostics.refused(why)
                else:
                    with approval_material.capture(self.host, peer, req) as captured, privacy_host.broker_scope(
                            self.host, peer if uid == os.getuid() else None):
                        if op == "reconnect":
                            ctl = host_diagnostics.reconnect_ctl(self.host, peer if uid == os.getuid() else None)
                            res = await asyncio.to_thread(host_diagnostics.execute, self.st, req, _reconnect_ctl=ctl)
                        else:
                            res = await asyncio.to_thread(host_diagnostics.execute, self.st, req)
                    res = approval_material.finish_capture(self.host, captured, peer, req, res)
                w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") == "policy_cli":
                from . import mail
                action, params = req.get("action"), req.get("params")
                if not isinstance(params, dict):
                    raise Refused("shape", "policy parameters")
                if action == "mail.test" and params == {"configuration":mail.read_config(self.st)}:
                    tool = "agentj mail"
                elif action == "calendar.write" and set(params) == {"remote", "subscription", "operation", "payload"} \
                        and isinstance(params["remote"], str) and isinstance(params["subscription"], dict) \
                        and params["operation"] in ("create", "update", "delete") and isinstance(params["payload"], dict):
                    tool = "agentj calendar"
                elif action == "payment" and set(params) == {"request", "destination", "credits_max", "currency"} \
                        and isinstance(params["request"], dict) and isinstance(params["destination"], dict):
                    from . import library, cloud
                    cfg = cloud.read_cloud(self.st)
                    expected = ({"url": cloud.api_url(self.st, cfg) + "/v1/host/data", "channel": cloud.channel_of(self.st),
                                 "host_id": cfg.get("host_id"), "tenant": cfg.get("tenant")} if cfg else None)
                    if params["destination"] != expected or params["request"].get("op") not in library.PRICES \
                            or type(params["credits_max"]) is not int or params["credits_max"] != library.price(params["request"]) \
                            or params["currency"] != "Agent J credits":
                        raise Refused("shape", "paid query")
                    tool = "agentj data"
                elif action == "broker.execute" and set(params) == {"argv", "cwd", "inputs", "environment_sha256"} \
                        and isinstance(params["argv"], list) and all(isinstance(v, str) for v in params["argv"]) \
                        and isinstance(params["cwd"], str) and isinstance(params["inputs"], list) \
                        and isinstance(params["environment_sha256"], str):
                    tool = "agentj report script"
                else:
                    raise Refused("shape", "policy action")

                observation = {}
                options = {'_receipt': observation} if action == 'broker.execute' else {}
                if payment:
                    options['_host_card'] = valid
                ans = await self.host.ask(tool, params, batch=False, **options)
                res = {"result":"approved" if ans.get("behavior") == "allow" else "denied"}
                if payment and not (valid and owner_live()):
                    res = {"result":"denied"}
                if action == 'broker.execute':
                    from .action_policy import CLI_REASONS
                    reason = observation.get('reason')
                    res.update(reason=reason if isinstance(reason, str) and reason in CLI_REASONS else 'unknown',
                               approval_card_shown=False if observation.get('approval_card_shown') is False else None)
                w.write((json.dumps(res)+"\n").encode())
                await w.drain(); w.close(); return
            if isinstance(req, dict) and req.get("t") == "upgrade":


                from . import update, upgrade_friend
                if not isinstance(req.get("op"), str):
                    raise Refused("shape", "upgrade: op")
                if req["op"] == "phone_offer" and set(req) == {"t", "op", "version"}:
                    res = await upgrade_friend.phone_offer(self.host, req["version"], peer)
                elif req["op"] == "request_owner":
                    res = await upgrade_friend.owner_request(self.host, req.get("version"), fenced=True)
                elif req["op"] == "friend":
                    res = await upgrade_friend.answer(self.host, fenced=True)
                else:                           # … and install / restart / rollback ops refuse during a friend turn
                    res = upgrade_friend.host_op_refusal(self.host, req) or \
                        await asyncio.to_thread(update.host_op, self.st, req, self._upgrade_mem)
                w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") == "harness_result":
                from . import switch_harness
                res = await asyncio.to_thread(switch_harness.host_result, self.st, req)
                w.write((json.dumps(res) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") in ("harness_job", "serve_ping"):



                if req["t"] == "serve_ping":
                    res = {"ok": True, "serve": "answering"}
                else:
                    from . import switch_harness
                    from . import opencode_switch_key
                    origin = await opencode_switch_key.capture_after_delivery(self.host, req, peer)
                    res = await asyncio.to_thread(switch_harness.host_job, self.st, req, **({"origin":origin} if origin else {}))
                    opencode_switch_key.admitted(self.host, req, res, origin)
                w.write((json.dumps(res) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") == "skills":



                from . import skills_cli
                h = self.host
                res = await asyncio.to_thread(skills_cli.execute, self.st, {**req, "by": "agent"}, getattr(h, "agent_cfg", None) or {},
                                              getattr(h, "lang", "zh"), getattr(h, "preferences", None))
                w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") == "wechat":
                ch = getattr(self.host, "wechat", None)
                res = await ch.agent_request(req) if ch is not None else {"ok": False, "why": "unavailable"}
                w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") == "calsync":


                from . import jcards_cal_remote
                res = await jcards_cal_remote.elevate_request(self.host, self.st, req)
                w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") == "plaza_uninstall":
                from . import plaza_uninstall
                w.write((json.dumps(await plaza_uninstall.handle(self.host, req), ensure_ascii=False) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") == "plaza_verify":      # #466: the fenced `agentj plaza verify`
                from . import plaza_host
                w.write((json.dumps(await plaza_host.verify(self.host, req), ensure_ascii=False) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") in ("plaza_install", "plaza_perm"):
                # #428: inside the Agent fence control.sock is hidden — `agentj plaza request` (and the older install's
                # permission card) reach serve here. Same handlers as control.sock: one signed card, serve installs.
                from . import plaza_host, plaza_perms

                def emit(ev, w=w):
                    w.write((json.dumps({"t": "card", **ev}) + "\n").encode())
                h = self.host
                res = await (plaza_host.handle(h, req, emit) if req["t"] == "plaza_install" else
                             plaza_perms.serve_card(h, req, emit))
                w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") in ("agentsrelay_full", "agentsrelay_full_status"):
                from . import relay_full

                def emit(ev, w=w):
                    w.write((json.dumps({"t": "card", **ev}) + "\n").encode())
                res = await (relay_full.handle(self.host, req, emit) if req["t"] == "agentsrelay_full" else
                             relay_full.query(self.host, req))
                w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") == "jcard_data":
                from . import jcards_card_data
                res = await asyncio.to_thread(jcards_card_data.serve_request, self.st.root, req)
                if callable(getattr(self.st, "log", None)):     # metadata only, never the content
                    self.st.log("jcard_data", action=str(req.get("op"))[:8], id=str(res.get("id") or "")[:32],
                                bytes=res.get("bytes"), result="ok" if res.get("ok") else str(res.get("why") or "?")[:16])
                w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") == "jcard_words":
                from . import jcards_learning_english
                res = await asyncio.to_thread(jcards_learning_english.serve_request, self.st.root, req)
                if callable(getattr(self.st, "log", None)):     # metadata only, never the words
                    op = req.get("op") if req.get("op") in ("inspect", "add") else "?"
                    self.st.log("jcard_words", action=op, result="ok" if res.get("ok") else str(res.get("why") or "?")[:16])
                w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") == "jcard_open":


                res = await self.host.jcard_open(req)
                w.write((json.dumps(res) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") in ("terminal_go", "terminal_read"):


                desk = self.host.term_desk
                res = await (desk.ctl_go(req, peer) if req["t"] == "terminal_go" else desk.ctl_read(req, peer))
                w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") == "files":
                from . import local_files
                if req.get("op") == "fetch":
                    issued = card_turn.capture(self.host)
                    res = await self.host.local_files.fetch(req, lambda: owner_live() and card_turn.live(self.host, issued))
                elif req.get("op") == "status":
                    res = {"ok": True, **local_files.snapshot(self.st)}
                else:

                    res = {"ok": False, "why": "local_prepare_required"}
                w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") == "admin_open":



                res = await asyncio.to_thread(self._admin_open)
                w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req,dict) and req.get('t')=='provider_profile':
                from . import provider_profiles


                result=await asyncio.to_thread(provider_profiles.execute,req.get('spec'))
                self.st.log('provider_profile',result='ok' if result.get('ok') else 'failed')
                w.write((json.dumps(result)+'\n').encode());await w.drain();w.close()
                return
            if isinstance(req, dict) and req.get("t") in ("mail_key", "mail_status"):

                mail = self.host.mail
                if mail is None:
                    res = {"ok": False, "why": "not_running"}
                elif req["t"] == "mail_status":
                    res = {"ok": True, **await asyncio.to_thread(mail.view)}
                else:
                    res = await mail.secret_card()
                w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") in ("automation_grant", "notify_request"):   # 0304 A3
                from . import automation_grant, notify_pending
                res = await (notify_pending.request(self.host, req, peer) if req["t"] == "notify_request" else
                             automation_grant.control(self.host, req, peer))
                w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and (req.get("t") == "workflow_mail" or
                                          req.get("t") == "mail_send" and "delivery_manifest" in req):
                from . import workflow_mail
                if not hasattr(self, "workflow_mail"):
                    self.workflow_mail = workflow_mail.Service(self.contacts)
                res = await (self.workflow_mail.send(req, peer) if req["t"] == "mail_send" else
                             self.workflow_mail.control(req, peer))
                w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") == "form":
                res = (await self.host.forms.agent(req) if peer is not None else
                       {"ok": False, "result": "refused", "why": "peer_unverified"})
                w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                await w.drain()
                w.close()
                return
            if isinstance(req, dict) and req.get("t") in ("contacts", "mail_send"):


                async def early(c):
                    w.write((json.dumps({"t": "card", "id": c["id"], "kind": "contact", "ttl": 600}) + "\n").encode())
                    await w.drain()
                if req["t"] == "mail_send":
                    res = await self.contacts.agent_send(req, peer)   # 0304 A3: kernel peer → task/hook identity
                elif req.get("op") == "card":
                    res = await self.contacts.card(req, early if req.get("early") is True else None)
                else:
                    res = await self.contacts.agent(req)
            elif isinstance(req, dict) and req.get("t") in ("core_mcp", "core_order"):
                # Harness owner-controlled requests use the existing authenticated host socket.
                from .core import hostside
                from .core.process_evidence import peer_pid
                core_peer = peer_pid(w)
                res = await hostside.handle(self.host, req, peer=core_peer)
            elif isinstance(req, dict) and req.get("t") == "secret_out":
                res = await self.out.send(req)
            elif isinstance(req, dict) and req.get("t") == "browser_creator":
                res = await self.creator.from_agent(req, peer if uid == os.getuid() else None)
            elif isinstance(req, dict) and req.get("t") == "browser_login":
                res = await self.login.request_from_agent(req, peer if uid == os.getuid() else None)
            elif isinstance(req, dict) and req.get("t") == "browser_login_result":
                res = self.login.result(req)
            elif isinstance(req, dict) and req.get("t") == "help_push":
                res = await self.help.push(req)
            elif isinstance(req, dict) and req.get("t") == "help_wait":
                res = await self.help.wait(req)
            elif isinstance(req, dict) and req.get("t") == "help_end":
                res = await self.help.end_req(req)
            elif isinstance(req, dict) and req.get("t") == "help_capture":
                res = await self.help.capture(req)
            elif isinstance(req, dict) and req.get("t") == "help_page":
                res = await self.help.page(req)
            elif isinstance(req, dict) and req.get("t") == "secret_result":

                reading = asyncio.ensure_future(self.result_of(req))
                cli_gone = asyncio.ensure_future(r.read())
                try:
                    await asyncio.wait({reading, cli_gone}, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    cli_gone.cancel()
                if not reading.done():
                    reading.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await reading
                    w.close()
                    return
                res = reading.result()
            elif isinstance(req, dict) and req.get("t") == "secret_status":
                res = await self.status_of(req)
            elif isinstance(req, dict) and req.get("t") == "file_status":
                peers = getattr(self.host, "peers", None)
                res = ({"result": "failure", "why": "broker_unavailable", "client_downloaded": False} if peers is None
                       else await peers.xfer.broker.file_status(req))
            elif isinstance(req, dict) and req.get("t") in ("sx", "file_show"):
                peers = getattr(self.host, "peers", None)
                cwd = req.get("cwd") if isinstance(req.get("cwd"), str) and os.path.isabs(req["cwd"]) else None
                if peers is None or (req.get("t") == "sx" and getattr(peers, "keys", None) is None):
                    res = {"result":"failure", "why":"no_owner_session", "client_downloaded":False} if req.get("t") == "file_show" else {"result":"refused", "why":"friends_off"}
                elif req.get("t") == "file_show":
                    res = await peers.xfer.broker.file_receipt(req)
                else:
                    res = peers.xfer.broker.receipt(req)
            else:
                if not isinstance(req, dict) or req.get("t") not in KINDS:
                    raise Refused("shape", "t: sudo | secret | secret_out | secret_result")
                card = sudo_card if req["t"] == "sudo" else norm_secret(req, self.st.root)
                card["reason"] = card["why"] if card["kind"] == "sudo" else card["purpose"]
                if card["kind"] == "secret":
                    spec = card['dest_spec']
                    origin = incoming_origin or {}
                    verified = origin.get('verified') is True and not origin.get('suspicious')
                    known_agent = caller == 'agent'
                    from . import shared_secret_request
                    native_receipt = (shared_secret_request.receipt(self.host, req, peer) if uid == os.getuid() else None)
                    if native_receipt or (shared_secret_request.concurrent(self.host.agent)
                            and (ctl_auth.refusal(peer, os.getpid(), agent_pids) is not None or not ctl_auth.has_tty(peer))):
                        res = native_receipt
                        if res is None:
                            outcome = 'native_main_call_missing' if fallback_proof == 'not_checked' else fallback_proof
                            self.st.log('secret_source_refused', code=chat_proof, outcome=outcome, status='source_missing')
                            res = await self._secret_refused(peer, chat_proof, outcome)
                        w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                        await w.drain()
                        w.close()
                        return
                    if not verified and (spec.get('keys') or origin or known_agent or caller == 'terminal'
                                         or fallback_proof == 'secret_request_not_owner'):
                        with contextlib.suppress(Exception):
                            self.st.log('secret_source_refused', code=chat_proof, outcome=fallback_proof,
                                        status='source_untrusted' if origin else 'source_missing')
                        res = await self._secret_refused(peer, chat_proof, fallback_proof, req)
                        w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
                        await w.drain()
                        w.close()
                        return
                    existing = await self._existing_secret_names(card, req)
                on_card = None
                if req.get("early") is True:
                    async def on_card(c):
                        w.write((json.dumps({"t": "card", "id": c["id"], "kind": c["kind"], "ttl": TTL[c["kind"]], "delivery_status": c.get("delivery_status", "unknown")}) + "\n").encode())
                        await w.drain()
                if card["kind"] == "sudo":

                    async def eof():
                        with contextlib.suppress(Exception):
                            await r.read()
                        if not gone.done():
                            gone.set_result(True)
                    watch = asyncio.create_task(eof())
                    res = await self._request(card, gone, on_card, _owner_live=owner_live if send else None)
                elif existing:


                    res = {"result": "already_saved", "name": card["name"], "dest": card["dest"]}
                else:


                    shown: dict = {}

                    async def note_card(c, inner=on_card):
                        shown["c"] = c
                        if inner is not None:
                            await inner(c)
                    report = None
                    if chat_source is not None:
                        chat, report = await self._chat_secret(*chat_source, card)
                        request = self._request(card, None, note_card, _chat=chat)
                    else:
                        request = self.request(card, None, note_card)
                    task = asyncio.ensure_future(request)
                    self.bg.add(task)
                    task.add_done_callback(self.bg.discard)
                    wait = req.get("wait")
                    wait = min(max(float(wait), 0.0), TTL["secret"] + 30.0) \
                        if isinstance(wait, (int, float)) and not isinstance(wait, bool) else TTL["secret"] + 30.0
                    cli_gone = asyncio.ensure_future(r.read())
                    try:
                        await asyncio.wait({task, cli_gone}, timeout=wait, return_when=asyncio.FIRST_COMPLETED)
                    finally:
                        cli_gone.cancel()
                    if task.done():
                        res = task.result()
                        if report is not None and (cli_gone.done() and not cli_gone.cancelled() or res.get('result') == 'questioned'):
                            report.detach()
                    else:
                        if report is not None:
                            report.detach()
                        else:
                            task.add_done_callback(self._secret_settled)
                        c = shown.get("c") or {}
                        res = {"result": "pending", "id": c.get("id", ""), "name": card["name"],
                               "secs": max(0, int(c.get("deadline", time.monotonic()) - time.monotonic()))}
        except Refused as e:
            res = {"result": "refused", "why": e.why, "detail": e.detail}
        except (ValueError, asyncio.TimeoutError, asyncio.LimitOverrunError):
            res = {"result": "refused", "why": "shape", "detail": "one JSON line"}
        except (OSError, ConnectionError):
            return
        finally:
            if app_scope is not None:
                app_scope.__exit__(None, None, None)
            if origin_token is not None:
                from .approval_review import ORIGIN
                ORIGIN.reset(origin_token)
            if verified_token is not None:
                from .card_turn import VERIFIED
                VERIFIED.reset(verified_token)
            if watch:
                watch.cancel()
        with contextlib.suppress(OSError, ConnectionError):
            w.write((json.dumps(res, ensure_ascii=False) + "\n").encode())
            await w.drain()
        w.close()



def client_request(st, req: dict, timeout: float = CMD_TIMEOUT_MAX + 400, on_card=None, path=None) -> dict:

    def unavailable(error=None):
        res = {"result": "unavailable"}
        if error is not None:
            from .names import ServeBusy
            failure = ServeBusy(type(error).__name__).response()
            failure.pop("ok")
            res.update(failure)
        return res

    path = pathlib.Path(path or os.environ.get(ENV) or st.perm_dir / SOCK_NAME)
    if on_card is not None:
        req = {**req, "early": True}
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        try:
            s.connect(str(path))
        except OSError as e:
            return unavailable(e)
        try:
            s.sendall((json.dumps(req, ensure_ascii=False) + "\n").encode())
        except OSError as e:
            return unavailable(e)
        buf = b""
        while True:
            while b"\n" not in buf:
                try:
                    chunk = s.recv(65536)
                except OSError as e:
                    return unavailable(e)
                if not chunk:
                    return {"result": "unavailable"}
                buf += chunk
            line, buf = buf.split(b"\n", 1)
            try:
                obj = json.loads(line)
            except ValueError:
                return {"result": "unavailable"}
            if isinstance(obj, dict) and obj.get("t") == "card" and on_card is not None:
                on_card(obj)
                continue
            return obj


MSG = {
    "questioned": "主人对这张卡有疑问，操作尚未执行，原卡仍在等待。请在主线程解释，不要重新发起或重复执行。/ The owner questioned this card. Nothing has run; the original card remains pending. Explain in the main thread; do not repeat the request or operation.",
    "denied": "确认未通过。/ The approval did not go through.",
    "dismissed": "主人关闭了确认卡，命令未执行。继续其他步骤，等主人重新发起后再请求这项确认。/ The owner closed the card. The command did not run. Continue independent steps and wait for a fresh owner request.",
    "verification_failed": "身份验证失败，命令未执行。请勿自行重发确认。/ Verification failed. The command did not run. Do not send the confirmation again on your own.",
    "timeout": "手机上没人处理，卡片已过期。/ Nobody answered on the phone; the card expired.",
    "remote_gone": "遥控器已断开：现在没有在线的遥控器，卡片没人处理已过期，命令没有执行。打开手机上的 Agent J，再重新运行这条命令。"
                   "/ Remote disconnected: no remote is online, so the card expired unanswered and the command did not run. "
                   "Open Agent J on your phone, then run the same command again.",
    "gone": "命令提前结束，卡片已撤回（sudo 卡要这条命令一直等到手机处理）。请用 10 分钟的 shell 超时重新运行。/ The command ended "
            "early, so the card was withdrawn (a sudo card needs its command to wait for the phone). Run it again with a 10-minute shell timeout.",
    "stopped": "已急停，没有发卡片。/ Agent J is stopped; no card was sent.",
    "locked": "管理员密码连续输错，已暂时锁定 {secs} 秒。/ Too many wrong passwords; locked for {secs} s.",
    "bad_password": "主机未接受管理员验证，命令未执行。请勿自行重发同一项确认。主人重新发起时，可手动输入主机密码，避免浏览器自动填入旧密码。/ The host did not accept administrator authentication. The command did not run. Do not send the same confirmation again. On a fresh owner request, type the host password manually if browser autofill may use an older one.",
    "no_device": "没有能批准的已配对手机。/ No paired phone that can approve.",
    "busy": "已经有太多张卡在等手机处理。/ Too many cards are already waiting on the phone.",
    "authority_changed": "请求已取消、会话已切换或配对已失效。请在已配对的遥控器上核对。/ Request cancelled, session changed or pairing expired. Check your paired remote.",
    "group_source": "这一轮没有核验过的主人或委托来源，不能请求批准，没有发卡片；不是主人手动拒绝。/ This turn has no verified owner or delegated source; no approval card was sent. The owner did not reject it.",
    "unavailable": "Agent J 没在运行（agentj service status）。/ Agent J is not running.",
    "local_auth_required": LOCAL_AUTH_HINT,
    "no_sudo": "这台Agent J 主机上没有 sudo。/ No sudo on the Agent J host.",
    "failed": "没有完成：{why}。/ Not done: {why}.",
    "refused": "请求不合格：{detail}。/ Request refused: {detail}.",
}

SECRET_MSG = {
    "gone": "卡片被撤回了：Agent J 服务停止或重启，手机上的提交没有保存。（命令被中断不会再撤回密钥卡。）请重新运行同一条命令，发一张新卡。"
            "/ The card was withdrawn because Agent J stopped or restarted; nothing was saved. (An interrupted command no longer "
            "withdraws a secret card.) Run the same command again for a new card.",
    "denied": "主人在手机上点了「不提供」，没有保存。不要反复追问；先问主人要不要重新发卡。/ The owner tapped \u201cDon't provide\u201d "
              "on the phone; nothing was saved. Do not keep asking; ask the owner before sending a new card.",
    "timeout": "10 分钟内手机上没人提交，卡片已过期，什么都没保存。/ Nobody submitted on the phone within 10 minutes; the card "
               "expired and nothing was saved.",
    "pending": "卡片还在手机上等主人处理（还剩 {secs} 秒）。不要再发卡，也不要让主人重填：主人提交后结果会以〔Agent J 系统提示〕自动告诉你；"
               "也可运行 `agentj secret result {id} --wait` 查看。/ Still waiting on the phone ({secs} s "
               "left). Do not send another card or ask the owner again: the outcome reaches you as an [Agent J system notice] once "
               "the owner submits. You can also run `agentj secret result {id} --wait`.",

    "already_saved": "{name} 已经保存在 {dest}，没有再发卡。直接使用，不要让主人重填；确实要换新值时加 --replace 重新运行。/ {name} is "
                     "already saved in {dest}; no card was sent. Use it and do not ask the owner again; add --replace only to "
                     "replace it with a new value.",
    "unknown": "没有这张卡的记录（id 不对，或记录已被新卡挤掉）。/ No record of that card.",
}
EXIT_CARD = 125
EXIT_PENDING = 75
EXIT_MISSING = 1


def secret_notice(res: dict, lang: str = "zh") -> str:

    en = lang == "en"
    r = res.get("receipt") or {}
    name, dest, rid = r.get("name") or res.get("name") or "?", r.get("dest") or "", res.get("id", "")
    tag = "[Agent J system notice]" if en else "〔Agent J 系统提示〕"
    if res.get("result") == "saved":
        if r.get("verify") == "fail":
            body = (f"The owner filled in the secret card: {name} is saved to {dest}, but the check failed "
                    f"({r.get('detail') or '?'}). Tell the owner; do not ask again unless they agree (then --replace)."
                    if en else f"主人已在手机上填好密钥卡：{name} 已保存到 {dest}，但校验没通过（{r.get('detail') or '?'}）。"
                               "先告诉主人；主人同意后再用 --replace 重新发卡，不要自行反复要。")
        else:
            body = (f"The owner filled in the secret card: {name} is saved to {dest}. Use it now; do not ask the owner for it "
                    "again." if en else f"主人已在手机上填好密钥卡：{name} 已保存到 {dest}。直接使用，不要再让主人填。")
    elif res.get("result") == "denied":
        body = (f"The owner tapped \u201cDon't provide\u201d on the secret card for {name}; nothing was saved. Do not keep "
                "asking." if en else f"主人在手机上对 {name} 的密钥卡点了「不提供」，没有保存。不要反复追问。")
    elif res.get("result") == "timeout":
        body = (f"Nobody filled in the secret card for {name} within 10 minutes; it expired and nothing was saved."
                if en else f"{name} 的密钥卡 10 分钟内没人填，已过期，什么都没保存。")
    else:
        body = (f"The secret card for {name} was not saved ({res.get('why') or 'failed'})." if en
                else f"{name} 的密钥卡没有存成（{res.get('why') or 'failed'}）。")
    return f"{tag} {body} ({rid[:8]})" if en else f"{tag}{body}（{rid[:8]}）"


def _say(res: dict, kind: str = "") -> str:
    if res.get("why") == "local_auth_required":
        return LOCAL_AUTH_HINT
    if res.get("outcome") == "denied":
        return "主人在手机上点了拒绝。/ The owner tapped Decline."
    table = {**MSG, **SECRET_MSG} if kind in ("secret", "secret_out") else MSG
    key = "remote_gone" if res.get("result") == "timeout" and res.get("offline") and table is MSG else res.get("result")
    if key == "refused" and not res.get("detail") and res.get("why") in ("group_source", "authority_changed"):
        key = res["why"]
    return table.get(key, str(res.get("result"))).format(
        secs=res.get("secs", ""), why=res.get("why", ""), detail=res.get("detail") or res.get("why") or "", id=res.get("id", ""),
        name=res.get("name") or "<NAME>", dest=res.get("dest", ""))


def cmd_sudo(a) -> int:
    from .state import State
    argv = list(a.command)
    if argv and argv[0] == "--":
        argv = argv[1:]
    if not argv:
        print("用法 / usage: agentj sudo --why '…' [--effect '…'] -- <command> [args…]", file=sys.stderr)
        return 2
    res = client_request(State(), {"t": "sudo", "argv": argv, "why": a.why, "effect": a.effect or "",
                                   "cwd": os.getcwd(), "timeout": a.timeout})
    if a.json:
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res.get("result") == "done" and res.get("code") == 0 else (res.get("code") or EXIT_CARD)
    if res.get("result") == "done":
        sys.stdout.write(res.get("stdout", ""))
        sys.stderr.write(res.get("stderr", ""))
        if res.get("truncated"):
            print(f"\n[agentj sudo: output cut at {MAX_OUT} bytes]", file=sys.stderr)
        return int(res.get("code") or 0)
    if res.get("result") == "timeout" and "stdout" in res:
        sys.stdout.write(res.get("stdout", ""))
        print("SUDO_RESULT: command_timeout", file=sys.stderr)
        return 124
    print(f"SUDO_RESULT: {res.get('result')} — {_say(res)}", file=sys.stderr)
    return EXIT_CARD


def _secret_report(res: dict, as_json: bool) -> int:

    if as_json:
        print(json.dumps(res, ensure_ascii=False))
    elif res.get("result") == "already_saved":
        print(f"SECRET_ALREADY_SAVED: {res.get('name')} → {res.get('dest')} — {_say(res, 'secret')}")
    elif res.get("result") == "saved":
        r = res["receipt"]
        v = {"ok": "校验通过 / check passed", "fail": f"校验失败 / check failed ({r.get('detail')})",
             "skipped": "未校验 / not checked"}[r["verify"]]
        fields = f" · {r['length']} chars · {r['fingerprint']}" if not r.get('names') else ""
        print(f"SECRET_SAVED: {r['name']} → {r['dest']}{fields} · {v}")
    elif res.get("why") == "secret_source" and res.get("reason_code"):
        code = res["reason_code"]
        print(f"SECRET_RESULT: refused — 被主机拒绝：{code} / Host refused: {code} — {res['detail']}", file=sys.stderr)
        if labels := ", ".join(res.get("blocking_tasks") or ()):
            print(f"等待后台任务 / Blocking tasks: {labels}", file=sys.stderr)
        if res.get("queue") == "queued":
            mins = max(1, int(res.get("expires_in") or 0) // 60)
            print(f"SECRET_QUEUE: queued · {res['ticket']} — 本轮仍在进行时后台任务一结束，主机就经原审批入口发卡，仍须主人在手机上批准；"
                  f"不要重复请求。本轮结束、急停、解绑或 {mins} 分钟后排队作废，再在主人回合重试。 / When background work ends while "
                  f"this turn still runs, the host sends the card through the usual approval; the owner still approves it. Do "
                  f"not repeat the request. The queue ends with this turn, a stop, an unpair or after {mins} min; then retry in "
                  f"an owner turn.", file=sys.stderr)
        elif res.get("queue_reason"):
            print(f"未排队 / Not queued: {res['queue_reason']}", file=sys.stderr)
        if res.get("retry_after") == "background_tasks_end_and_owner_turn":
            print("后台任务结束后，在主人前台回合再试。 / Retry in the owner's foreground turn after background work ends.",
                  file=sys.stderr)
    else:
        print(f"SECRET_RESULT: {res.get('result')} — {_say(res, 'secret')}", file=sys.stderr)
    if not as_json and (res.get("key_hint") or (res.get("receipt") or {}).get("key_hint")) == "short":
        from .keyhint import HINT
        print(f"KEY_HINT: {HINT['zh']} / {HINT['en']}", file=sys.stderr)
    if res.get("result") == "pending":
        return EXIT_PENDING
    if res.get("result") == "already_saved":
        return 0
    if res.get("result") != "saved":
        return EXIT_CARD
    return 0 if res["receipt"]["verify"] != "fail" else 3


def _sx_report(res: dict, as_json: bool) -> int:

    if as_json:
        print(json.dumps(res, ensure_ascii=False))
    elif res.get("result") == "saved":
        r = res["receipt"]
        where = f"← {r['from']}" if r.get("from") else f"→ {r.get('to')}"
        sig = " · 已签授权单 / grant signed" if res.get("signed") else " · 用已签的授权单 / under a signed grant"
        print(f"SECRET_MOVED: {r['name']} {where} · {r['dest']} · {r['length']} chars · {r['fingerprint']} · grant {r['grant'][:8]}{sig}")
    elif res.get("result") == "pending":
        print("SECRET_TASK_PENDING: " + json.dumps(res, ensure_ascii=False))
        print("Wait for SECRET_TASK_RESULT; do not retry")
        return 0
    elif res.get("result") == "signed":
        print(f"GRANT_SIGNED: {res['grant']} · {res['steps']} steps · until "
              f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(res['exp']))} — 对端主机按它执行，不再弹卡 / the other hosts act on it, no more cards")
    elif res.get("result") == "list":
        if res.get("usable_after",0) > time.time():
            print("急停后的授权安全窗口 / Task grants usable after: " + time.strftime("%Y-%m-%d %H:%M:%S",time.localtime(res["usable_after"])))
        for r in res.get("items") or []:
            when = time.strftime("%m-%d %H:%M", time.localtime(r.get("exp", 0)))
            print(f"{r['grant']}  {r['dir']:11} {r.get('by') or '':12} until {when}  {r['title']}")
            for i, ln in enumerate(r.get("steps") or []):
                print(f"    {i + 1}. {ln}{'  [used]' if (r.get('used') or {}).get(str(i)) else ''}")
        for rv in res.get("revocations") or []:
            if rv.get("pending"):
                print(f"{rv['grant']}  撤回待确认 / revocation pending: {len(rv['pending'])}")
        if not res.get("items"):
            print("（没有生效的授权单 / no live grants）")
    elif res.get("result") == "revoked":
        print(f"GRANT_REVOKED: {res['grant']} · 本机已撤回，等待 {res.get('pending', 0)} 台主机确认 / revoked here; waiting for peer acknowledgement")
    else:
        why = {"not_same_owner": "对方不是「同一个主人」好友 / not a Same owner friend",
               "caller": "须由主人自己的主 Agent 会话在主人回合里单独运行这条命令（不接管道、分号或 $变量）/ run this as one plain command from the owner's own main Agent session during an owner turn (no pipes, ';' or $variables)",
               "old_peer": "对方的 Agent J 版本太旧，先升级它 / the other host's Agent J is too old: upgrade it first",
               "owner": "主人拒绝或没有批准 / the owner declined or did not answer",
               "no_passkey": "批准没有经过 Face ID / 指纹 / the allow carried no Face ID",
               "unknown_cred": "签名的遥控器对方还不认（请换一台已认可的遥控器签）/ the other host does not know the signing remote",
               "no_roster": "请先绑定原有 Face ID 的遥控器名单，并重新确认同主人对码 / bind the existing remote key roster, then confirm Same owner again",
               "not_found": "持有方没有这个名字的密钥 / the holder has no key by that name",
               "dest": "存放位置不可用 / the destination is not usable",
               "rate": "太频繁，稍后再试 / too many, try later", "replay": "这一步已经用过 / this step was used",
               "cooldown": "急停后十分钟内不签新授权，普通任务仍可继续 / new grants wait through the 10-minute post-stop safety window; ordinary tasks may continue",
               "expired": "授权单已过期 / the grant expired", "timeout": "对方主机没有回应 / no answer from the other host",
               "offline": "对方主机不在线 / the other host is offline", "estop": "已急停 / Stop everything is on"}.get(
                   str(res.get("why")), str(res.get("why") or res.get("result")))
        if res.get("usable_after"):
            why += " · " + time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(res["usable_after"]))
        print(f"SECRET_XFER: {res.get('result')} — {why}" + (f" ({res['detail']})" if res.get("detail") else ""), file=sys.stderr)
    return 0 if res.get("result") in ("saved", "pending", "signed", "list", "revoked") else EXIT_CARD


def _sx_cmd(a) -> int:
    from .state import State
    req = {"t": "sx", "op": a.action, "cwd": os.getcwd()}
    if a.action in ("ask", "give"):
        if not a.peer or not a.name or not a.why:
            print("需要 --peer <同主人好友> --name <变量名> --why <理由> / needs --peer, --name and --why", file=sys.stderr)
            return 2
        req.update(peer=a.peer, name=a.name, why=a.why, dest=a.dest or "", src=a.src or "")
    elif a.action == "grant":
        if not a.file:
            print("需要 --file <授权单.json> / needs --file", file=sys.stderr)
            return 2
        try:
            with open(a.file, encoding="utf-8") as f:
                req["plan"] = json.load(f)
        except (OSError, ValueError) as e:
            print(f"读不了授权单文件 / cannot read the plan: {e}", file=sys.stderr)
            return 2
    elif a.action == "grants" and a.revoke:
        req["revoke"] = a.revoke
    return _sx_report(client_request(State(), req, timeout=900), a.json)


def cmd_secret(a) -> int:
    from .state import State
    if a.action in ("run", "runs"):
        from . import secret_run
        return secret_run.command(a) if a.action == "run" else secret_run.runs_command(a)
    if getattr(a, "command", None):
        print(f"多余的参数 / unexpected arguments: {' '.join(a.command)}", file=sys.stderr)
        return 2
    names = a.name if isinstance(a.name, list) else [a.name] if a.name else []
    a.name = names[-1] if names else None
    if a.action in ("ask", "give", "grant", "grants"):
        return _sx_cmd(a)
    if a.action == "log":
        return cmd_log(a)
    if a.action == "send":
        from . import secret_out
        return secret_out.cmd_send(a)
    if a.action == "status":
        return _secret_status(a)
    if a.action == "result":
        res = client_request(State(), {"t": "secret_result", "id": a.id or "", "wait": REQUEST_WAIT if a.wait else False})
        if res.get("result") == "list":
            if a.json:
                print(json.dumps(res, ensure_ascii=False))
                return 0
            for r in res.get("items") or []:
                when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r.get("at", 0)))
                print(f"{when}  {r.get('id')}  {r.get('kind', '?'):10}  {r.get('result', '?'):9}  {r.get('name', '')}")
            if not res.get("items"):
                print("（没有记录 / no entries）")
            return 0
        if res.get("kind") == "secret_out":
            from . import secret_out
            return secret_out.report(res, a.json)
        return _secret_report(res, a.json)

    def on_card(c):
        status = c.get("delivery_status", "unknown")
        headline, english = _secret_card_delivery_copy(status)
        print(f"SECRET_CARD: {c['id']} — {headline}（有效 {c.get('ttl', TTL['secret']) // 60} 分钟），本命令最多等 {REQUEST_WAIT} 秒。"
              f"若本命令被中断（超时/被杀），卡片仍然有效，主人提交后结果会以〔Agent J 系统提示〕自动告诉你；也可运行 "
              f"`agentj secret result {c['id']}` 查看结果（加 --wait 可等）。不要再发卡。/ {english}; this command "
              f"waits up to {REQUEST_WAIT} s. If it is interrupted the card stays valid and the outcome reaches you as an "
              f"[Agent J system notice]; or run `agentj secret result {c['id']}` later. Do not send another card.",
              file=sys.stderr, flush=True)
    a.name = names
    res = client_request(State(), {**secret_request_payload(a, os.getcwd()), "wait": REQUEST_WAIT}, on_card=on_card)
    if res.get("result") == "native_pending":
        receipt = json.dumps(res)
        print(receipt if a.json else "SECRET_TASK_PENDING: " + receipt)
        if not a.json:
            print("主机核对本次主会话工具的执行回执后发卡。请等系统提示。 / "
                  "The host checks this main-session tool receipt before delivering the card. Wait for the host notice.",
                  file=sys.stderr)
        return 0
    return _secret_report(res, a.json)


def secret_request_payload(args, cwd):
    names = args.name or []
    key_args = {"names": names} if len(names) > 1 else {"name": names[0] if names else None}
    return {"t": "secret", **key_args, "purpose": args.purpose, "dest": args.dest,
            "verify_url": args.verify_url or "", "verify_header": args.verify_header or "",
            "verify_cmd": args.verify_cmd or "", "cwd": cwd, "replace": bool(getattr(args, "replace", False))}


def _secret_card_delivery_copy(status):
    """Describe fan-out delivery without implying every remote received it."""
    copies = {
        "sent": ("已发送到已配对遥控器，等待填写", "Sent to the paired remote, awaiting input"),
        "partial": ("部分设备已送达，其余排队/失败", "Partially delivered; remaining remotes are queued or failed"),
        "queued": ("批准卡已排队，等待已配对遥控器连接", "Card queued, waiting for a paired remote to connect"),
        "unpaired": ("当前没有可接收批准卡的已配对遥控器", "No paired remote is eligible to receive the card"),
        "failed": ("批准卡投递失败", "Approval card delivery failed"),
    }
    return copies.get(status, ("批准卡待投递", "Approval card pending delivery"))


def _secret_status(a) -> int:
    from . import uv_list
    from .state import State
    name = a.name or a.id or ""
    req = {"t": "secret_status", "name": name, "cwd": os.getcwd()}
    if a.dest:
        req["dest"] = a.dest
    res = client_request(State(), req)
    if a.json:
        print(json.dumps(res, ensure_ascii=False))
    if res.get("result") != "status":
        if not a.json:
            print(f"SECRET_STATUS: {res.get('result')} — {_say(res, 'secret')}", file=sys.stderr)
        return EXIT_CARD
    st = res.get("status")
    if not a.json:
        if st == "saved":
            when = time.strftime(" %Y-%m-%d %H:%M:%S", time.localtime(res["at"])) if res.get("at") else ""
            dest = f" → {res['dest']}" if res.get("dest") else ""
            bad = " · 上次校验失败 / last check failed" if res.get("verify") == "fail" else ""
            # The in-process upgrade check can still have the predecessor's uv_list loaded.
            hint = getattr(uv_list, "SECRET_RUN_HINT", "")
            print(f"SECRET_STATUS: saved — {name}{dest}{when}{bad} · 已保存，直接使用，不要让主人重填。/ Saved; use it, do not ask "
                  "the owner again." + (f" {hint}" if hint else ""))
        elif st == "pending":
            print(f"SECRET_STATUS: pending — {_say({'result': 'pending', 'secs': res.get('secs', ''), 'id': res.get('id', ''), 'name': name}, 'secret')}")
        else:
            gone = "（以前存过，但目标位置里已经没有了）/ (saved once, but no longer at the destination) " if res.get("gone_from_dest") else ""
            print(f"SECRET_STATUS: missing — {name} {gone}还没有保存；需要时用 `agentj secret request` 发卡。/ Not saved yet; send a card "
                  "with `agentj secret request` if it is needed.")
    return {"saved": 0, "pending": EXIT_PENDING}.get(st, EXIT_MISSING)


def cmd_log(a) -> int:
    from .state import State
    st = State()
    rows = read_log(st)
    bad = 0
    for r in rows[-(getattr(a, "n", None) or 50):]:
        chk = check_record(st, r)
        bad += chk == "bad"
        when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r.get("ts", 0)))
        what = r.get("name") or (r.get("argv_sha256") or "")[:12]
        print(f"{when}  {r.get('kind', '?'):6}  {r.get('result', '?'):12}  {r.get('device') or '-':16}  {what}  [{chk}]")
    if not rows:
        print("（没有记录 / no entries）")
    return 1 if bad else 0


def add_parser(sub) -> None:
    sp = sub.add_parser("sudo", help="请手机上的人批准并输入管理员密码，执行一条 sudo 命令（Agent 只拿到输出）/ run one command "
                                     "with sudo after the human approves it and types the password on the phone",
                        description="The phone shows the exact command, why, and what it changes; the password is typed "
                                    "there, sealed to the Agent J host and given to `sudo -S -k` on stdin. You only get the output.")
    sp.add_argument("--why", required=True, help="这条命令是做什么用的，用大白话写（手机上第一行显示；至少 6 个汉字或 12 个英文字符，"
                                                  "不能只是重复命令）/ what the command is for, in plain words (shown first on the "
                                                  "phone; ≥ 6 CJK or 12 Latin characters, not the command repeated)")
    sp.add_argument("--effect", default="", help="会改什么 / what it changes (shown on the phone)")
    sp.add_argument("--timeout", type=int, default=CMD_TIMEOUT, help=f"命令最长运行秒数（≤ {CMD_TIMEOUT_MAX}）")
    sp.add_argument("--json", action="store_true")
    sp.add_argument("command", nargs="+", help="-- <command> [args…]")
    sp.set_defaults(fn=lambda a: sys.exit(cmd_sudo(a)))
    add_secret_parser(sub)


def add_secret_parser(sub) -> None:
    sc = sub.add_parser("secret", help="request：请手机上的人把一个 API Key 贴进来，直接存进文件（Agent 看不到值）· send：把主人自己的"
                                       "密钥/配置发到他的手机，Face ID 后领取 · result：查看一张卡的结果 · log / request: the human pastes a "
                                       "key on the phone, saved to a file · send: hand the owner their own secret on the phone (Face ID) · "
                                       "result: a card's outcome · log · ask / give：同一个主人的两台 Agent J 主机之间搬密钥（发起的遥控器"
                                       "Face ID 一次）· grant：一张同主人任务授权单 / move a key between Same owner hosts; one signed grant",
                        description="request waits for the phone (≤ 10 min) but the card does not depend on it: if the command is "
                                    "interrupted, run `agentj secret result <id>` later. send returns at once; the value never "
                                    "appears in its output. ask / give / grant (PROTOCOL §17.13): one Face ID on this host's remote "
                                    "signs the grant, valid 24 h; the other Same owner host checks that signature itself.")
    sc.add_argument("action", choices=["request", "send", "result", "status", "log", "ask", "give", "grant", "grants", "run", "runs"])
    sc.add_argument("id", nargs="?", help="result：卡片 id（request/send 打印的）；不写 = 最近十张 · status：变量名")
    sc.add_argument("--name", action="append", help="request：可重复传入变量名 · send：手机上显示的名字 / repeat for keys in one env file")
    sc.add_argument("--purpose", help="用途（手机上原样显示）")
    sc.add_argument("--dest", help="存到哪：env:<文件>[#KEY]（.env 一行）或 file:<路径>（整个文件）")
    sc.add_argument("--verify-url", dest="verify_url", help="只读校验：GET 这个 https 地址，2xx = 有效")
    sc.add_argument("--verify-header", dest="verify_header", help="校验请求头模板，默认 'Authorization: Bearer {value}'")
    sc.add_argument("--verify-cmd", dest="verify_cmd", help="已禁用；请使用 --verify-url（不运行沙箱外命令）")
    sc.add_argument("--file", help="send：把这个文件（≤ 256 KiB）交给主人，手机上可下载 · grant：授权单 JSON")
    sc.add_argument("--value-from", dest="value_from", help="send：一段文本，从 env:<变量名> 或 file:<路径> 读（不要写在命令行上）")
    sc.add_argument("--ttl", type=int, default=None, help="send：多少秒内可领（30–600，默认 600）")
    sc.add_argument("--wait", action="store_true", help="result / send：等到有结果（领取、过期或拒绝）")
    sc.add_argument("--replace", action="store_true", help="request：目标里已经有这个值时仍然发卡换新值（默认不再打扰主人）")
    sc.add_argument("--peer", help="ask / give：同一个主人的另一台 Agent J 主机（好友名或 ID）/ a Same owner friend")
    sc.add_argument("--why", help="ask / give：为什么要搬这把密钥（卡上原样显示）/ why (shown on the card)")
    sc.add_argument("--src", help="give：本机密钥在哪 env:<文件>#KEY 或 file:<路径>（不写 = 本机登记的位置）· ask：对方主机上的位置")
    sc.add_argument("--revoke", help="grants：撤回本机签过的一张授权单（编号）/ withdraw a grant this host signed · runs: revoke one")
    sc.add_argument("--timeout", type=int, help="run：最长秒数（默认 1800，≤ 7200）")
    sc.add_argument("command", nargs="*", help="run：-- <解释器> <脚本> [参数…]：让脚本用已存的密钥跑，Agent 只拿到打码后的输出；"
                                               "首次一张 Face ID 卡，之后同一脚本、同一密钥免卡；脚本一改就要重新授权 · runs：列出 / 撤销")
    sc.add_argument("--json", action="store_true")
    sc.set_defaults(fn=lambda a: sys.exit(cmd_secret(a)))
