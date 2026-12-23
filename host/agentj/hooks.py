"""P366 webhooks, the host's half (AGENTJ-HOOKS-SPEC): the hook registry, the signature checks, replay / dedupe, the seat
quotas and the envelope the main Agent reads. No network and no serve here — `hook_service.py` wires this into serve.

Developer reference: documentation/notes/P0263-HOST-REFERENCE.md#hooks.
"""
from __future__ import annotations

import base64
import contextlib
import copy
import hashlib
import hmac
import ipaddress
import json
import os
import pathlib
import re
import secrets
import shutil
import time

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

from . import privacy, wire

HOOK_HOST = "hook.agentj.app"
LIFE = ("once", "ttl", "resident")
AUTH_KINDS = ("stripe", "github", "hmac", "bearer", "token")
ALGOS = {"sha256": hashlib.sha256, "sha1": hashlib.sha1, "sha512": hashlib.sha512}
HOOKS_MAX, RESIDENT_MAX = 20, 10            # live hooks per seat (D3)
DAY_MAX, PER_MIN = 1000, 60                 # accepted deliveries per seat per day · per hook per minute
HOOK_DAY_MAX = 500
BODY_MAX, HEAD_MAX = 65536, 8192
TOLERANCE = 300                             # s, timestamped signatures
SEEN_MAX, KEEP = 5000, 7 * 86400            # dedupe keys per hook · records / deliveries / ended hooks
QUEUE_MAX, QUEUE_TTL = 20, 86400            # deliveries waiting for `agentj hook wait`
ONCE_DEF, ONCE_MAX = 86400, 7 * 86400
TTL_DEF, TTL_MAX = 86400, 30 * 86400
GRACE_DEF, GRACE_MAX = 86400, 7 * 86400
IP_MAX, NOTE_MAX, NAME_MAX = 64, 200, 40
FAIL_WARN = 50                              # signature failures per hook per hour → one notice to the owner
PREVIEW_MAX = 3000                          # body characters the Agent's envelope carries (the full text is on disk)
ID_RE = re.compile(r"[A-Za-z0-9_-]{22}")
DELIVERY_RE = re.compile(r"d[0-9a-f]{12}")
TARGET_RE = re.compile(r"main|owner|wait|order:o\d{8}-\d{6}-[0-9a-f]{4}|bot:[a-f0-9]{32}")
HEADER_RE = re.compile(r"[A-Za-z0-9-]{1,64}")
SEAL_HEADER, SEAL_V = "X-AgentJ-Seal", "v1"
SEAL_SUITE = "HPKE base · DHKEM(X25519, HKDF-SHA256) · HKDF-SHA256 · ChaCha20-Poly1305"
SEAL_INFO = b"agentj-hook-seal-v1\n"
KID_RE = re.compile(r"[A-Za-z0-9_-]{8}")
WAKE_FIELD_MAX, WAKE_VALUE_MAX, WAKE_VALUES_MAX = 64, 100, 32
SKIPPED = "skipped"                         # a delivery's result: checked and logged, but the hook's wake rule left everyone asleep
ID_HEADERS = ("webhook-id", "idempotency-key", "x-request-id", "x-event-id", "svix-id")
def owner_secret_paths(root, home: str) -> list[str]:
    """R-0081 r1: the default secret file of every hook registered as an owner channel (credential list, fence hides them)."""
    try:
        with open(pathlib.Path(root) / "hooks" / "hooks.json", encoding="utf-8") as f:
            hs = json.load(f).get("hooks")
    except (OSError, ValueError, AttributeError, TypeError):
        return []
    return [os.path.join(home, ".local/share/agentj-hooks", h["id"] + ".secret") for h in (hs.values() if isinstance(hs, dict) else ())
            if isinstance(h, dict) and h.get("owner") and isinstance(h.get("id"), str) and ID_RE.fullmatch(h["id"])]


OWNER_FIELDS = ("id", "name", "preset", "life", "auth", "ip_allow", "target", "e2e", "seal", "note")

PRESETS = {   # scenario → defaults (every field can be overridden on the command line)
    "automation-report": {"life": "resident", "auth": {"kind": "bearer"}, "target": "main", "notify": "digest",
                          "zh": "自动化报告（失败、部分完成即时交主 Agent；成功的例行报告进每晚 21:00 摘要）",
                          "en": "automation reports (failure or partial → the main Agent at once; routine successes → the 21:00 digest)"},
    "callback": {"life": "once", "auth": {"kind": "hmac"}, "target": "main",
                 "zh": "第三方任务完成回调（视频、渲染、转写、爬取）", "en": "a third-party job finished (video, render, transcript, crawl)"},
    "stripe": {"life": "resident", "auth": {"kind": "stripe"}, "target": "owner",
               "zh": "Stripe 收款、退款、订阅", "en": "Stripe payments, refunds, subscriptions"},
    "github": {"life": "resident", "auth": {"kind": "github"}, "target": "main",
               "zh": "GitHub push / PR / issue / release", "en": "GitHub push / PR / issue / release"},
    "hmac": {"life": "ttl", "auth": {"kind": "hmac"}, "target": "main",
             "zh": "任意支持 HMAC 签名的服务", "en": "any service that signs with HMAC"},
    "bearer": {"life": "ttl", "auth": {"kind": "bearer"}, "target": "main",
               "zh": "任意能带固定请求头的服务", "en": "any service that can send a fixed header"},
    "alert": {"life": "resident", "auth": {"kind": "bearer"}, "target": "owner",
              "zh": "服务器告警、uptime 监控", "en": "server alerts, uptime monitors"},
    "form": {"life": "resident", "auth": {"kind": "token"}, "target": "owner",
             "zh": "表单提交（只能填一个 URL 的服务）", "en": "form submissions (services that take only a URL)"},
    "ping": {"life": "resident", "auth": {"kind": "token"}, "target": "owner",
             "zh": "定时 ping：cron / 备份脚本「我还活着」", "en": "scheduled ping: a cron / backup job saying it ran"},
}


class HookError(ValueError):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(code)
        self.code, self.detail = code, detail


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64u(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def hookbox_of(mbox: str) -> str:
    """The public box id: b64url(SHA-256("agentj/hookbox/v1\\n" ‖ mbox_raw16)[0:16]) — one-way from the mailbox."""
    return b64u(hashlib.sha256(b"agentj/hookbox/v1\n" + unb64u(mbox)).digest()[:16])


def new_id() -> str:
    """22 b64url characters. The first is a letter or a digit: a command line reads an id that starts with `-` as an option."""
    while True:
        hid = b64u(secrets.token_bytes(16))
        if hid[0].isalnum():
            return hid


def new_secret() -> bytes:
    """A generated hook secret: 43 b64url characters. The stored key IS this string (HMAC key bytes, bearer / URL token)."""
    return b64u(secrets.token_bytes(32)).encode()


def url_of(hb: str, hook: dict, token: str | None = None, host: str = HOOK_HOST) -> str:
    base = f"https://{host}/{hb}/{hook['id']}"
    if hook.get("auth", {}).get("kind") == "token":
        return base + "/" + (token if token else "<令牌/token>")
    return base


def parse_duration(v, default: int, cap: int) -> int:
    """'30m' · '24h' · '7d' · '90s' · seconds → seconds, 60 s … cap."""
    if v in (None, ""):
        return default
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        n = int(v)
    else:
        m = re.fullmatch(r"\s*(\d{1,7})\s*([smhd]?)\s*", str(v))
        if not m:
            raise HookError("bad_duration", str(v)[:20])
        n = int(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]
    if n < 60 or n > cap:
        raise HookError("bad_duration", f"60s–{cap // 86400}d")
    return n


def _clean_name(v) -> str:
    s = " ".join(str(v or "").split())
    if any(ord(c) < 32 for c in s):
        raise HookError("bad_name")
    return s[:NAME_MAX]


def check_ips(v) -> list[str]:
    if v in (None, ""):
        return []
    if not isinstance(v, list) or len(v) > IP_MAX:
        raise HookError("bad_ip", f"≤ {IP_MAX}")
    out = []
    for x in v:
        try:
            out.append(str(ipaddress.ip_network(str(x).strip(), strict=False)))
        except ValueError:
            raise HookError("bad_ip", str(x)[:50]) from None
    return out


def check_auth(a, kind_default: str) -> dict:
    a = dict(a or {})
    kind = a.get("kind") or kind_default
    if kind not in AUTH_KINDS:
        raise HookError("bad_auth", str(kind)[:20])
    out = {"kind": kind}
    if kind in ("hmac", "bearer"):
        h = a.get("header") or ("X-Signature" if kind == "hmac" else "Authorization")
        if not HEADER_RE.fullmatch(str(h)):
            raise HookError("bad_header", str(h)[:64])
        out["header"] = str(h)
    if kind == "hmac":
        algo, encd = a.get("algo") or "sha256", a.get("encoding") or "hex"
        signed = a.get("signed") or "body"
        if algo not in ALGOS or encd not in ("hex", "base64") or signed not in ("body", "ts.body"):
            raise HookError("bad_auth", "algo sha256|sha1|sha512 · encoding hex|base64 · signed body|ts.body")
        prefix = str(a.get("prefix") or "")
        if len(prefix) > 16 or any(ord(c) < 33 for c in prefix):
            raise HookError("bad_auth", "prefix")
        ts = str(a.get("ts_header") or "")
        if signed == "ts.body" and not ts:
            ts = "X-Timestamp"
        if ts and not HEADER_RE.fullmatch(ts):
            raise HookError("bad_header", ts[:64])
        out.update(algo=algo, encoding=encd, signed=signed, prefix=prefix, ts_header=ts)
    if kind in ("hmac", "bearer", "token"):
        idh = str(a.get("id_header") or "")
        if idh and not HEADER_RE.fullmatch(idh):
            raise HookError("bad_header", idh[:64])
        out["id_header"] = idh
    return out


def e2e_ok(auth: dict) -> None:
    """End-to-end delivery needs HMAC over `{ts}.{plaintext}`: bearer / URL tokens ride in the clear beside the ciphertext (a
    relay that saw one could seal its own event), Stripe / GitHub cannot encrypt at all, and a body-only HMAC in the clear
    header would show the relay which deliveries carry the same plaintext (review L1)."""
    if auth.get("kind") != "hmac" or auth.get("signed") != "ts.body":
        raise HookError("e2e_needs_hmac", auth.get("kind", "") + ("" if auth.get("kind") != "hmac" else " --signed body"))


def wake_text(v) -> str | None:
    """A body / rule value as the text the wake rule compares; None = nothing comparable (null, empty, a list, an object)."""
    if isinstance(v, str):
        return v.strip() or None
    return json.dumps(v) if isinstance(v, (bool, int, float)) else None


def check_wake(w) -> dict:
    """The wake rule {"field": <top-level body field>, "values": [allowed, …]}: only deliveries whose field holds one of the
    values wake anyone. It narrows noise and is no access check, so it never needs a card."""
    field, values = (w.get("field"), w.get("values")) if isinstance(w, dict) else (None, None)
    if (not isinstance(field, str) or not field.strip() or len(field.strip()) > WAKE_FIELD_MAX
            or any(ord(c) < 32 for c in field.strip()) or not isinstance(values, list)):
        raise HookError("bad_wake")
    out = list(dict.fromkeys(wake_text(v) for v in values))
    if not out or len(out) > WAKE_VALUES_MAX or any(v is None or len(v) > WAKE_VALUE_MAX or any(ord(c) < 32 for c in v) for v in out):
        raise HookError("bad_wake", f"1–{WAKE_VALUES_MAX}")
    return {"field": field.strip(), "values": out}


def wake_skip(h: dict, body: bytes) -> dict | None:
    """{"field", "value"} when the hook's wake rule says to leave this (already verified) delivery in the log only, else None.
    Anything unclear wakes as usual: no rule, a body that is not a JSON object, the field missing or not comparable."""
    w = h.get("wake")
    if not isinstance(w, dict) or not isinstance(w.get("values"), list):
        return None
    try:
        v = json.loads(body)
    except (ValueError, RecursionError):
        return None
    got = wake_text(v.get(w.get("field"))) if isinstance(v, dict) else None
    if got is None or got in w["values"]:
        return None
    shown = "".join(c if c.isprintable() else " " for c in inert(privacy.owner_text(got[:40])))
    return {"field": w["field"], "value": shown}


def target_ok(t) -> bool:
    return isinstance(t, str) and bool(TARGET_RE.fullmatch(t))


def build(spec: dict, by: str, now: float | None = None) -> dict:
    """A new hook from a create request (preset defaults, then the given fields). Raises HookError."""
    now = time.time() if now is None else now
    preset = spec.get("preset") or "hmac"
    if preset not in PRESETS:
        raise HookError("bad_preset", str(preset)[:20])
    p = PRESETS[preset]
    life = spec.get("life") or p["life"]
    if life not in LIFE:
        raise HookError("bad_life", str(life)[:20])
    target = spec.get("target") or p["target"]
    if not target_ok(target):
        raise HookError("bad_target", str(target)[:60])
    expires = None
    if life == "once":
        expires = now + parse_duration(spec.get("ttl"), ONCE_DEF, ONCE_MAX)
    elif life == "ttl":
        expires = now + parse_duration(spec.get("ttl"), TTL_DEF, TTL_MAX)
    given = {**p["auth"], **(spec.get("auth") or {})}
    if spec.get("e2e") is True and given.get("kind") == "hmac":
        given.setdefault("signed", "ts.body")
    auth = check_auth(given, p["auth"]["kind"])
    note = str(spec.get("note") or "").strip()
    if len(note) > NOTE_MAX:
        raise HookError("too_long", "note")
    e2e = spec.get("e2e") is True
    if e2e:
        e2e_ok(auth)
    wake = {"wake": check_wake(spec["wake"])} if spec.get("wake") is not None else {}
    return {**wake, "e2e": e2e, "seal": None, "id": new_id(), "name": _clean_name(spec.get("name")) or preset, "preset": preset, "life": life,
            "expires": round(expires) if expires else None, "target": target, "auth": auth,
            "ip_allow": check_ips(spec.get("ip_allow")), "enabled": spec.get("enabled") is not False, "note": note,
            "created": {"by": by, "at": round(now)}, "approved": None,
            "state": "pending" if life == "resident" else "active", "ended": None, "last": None}


def card_text(h: dict, url: str, lang: str = "zh", plain_again: bool = False) -> str:
    """What the owner's approval card shows (and the phone signs) for a resident hook. `plain_again`: the change turns
    end-to-end encryption off — said first, in its own line (review L4)."""
    if plain_again:
        lead = ("Turn OFF end-to-end encryption: from now on the body crosses our relay in the clear.\n" if lang == "en" else
                "关闭端到端加密：之后内容会以明文经过我们的中继。\n")
        return lead + card_text(h, url, lang)
    a = h["auth"]
    how = a["kind"] + (f" ({a.get('header')})" if a.get("header") else "")
    ips = ", ".join(h["ip_allow"]) if h["ip_allow"] else ("不限" if lang != "en" else "any")
    w = h.get("wake")
    if lang == "en":
        mode = ("end-to-end encrypted (our relay forwards ciphertext only)" if h.get("e2e") else
                "plain through our relay (in memory only, never stored or read)")
        return (f"Open a resident webhook 「{h['name']}」 ({h['preset']}) — a public entry that stays until you revoke it.\n"
                f"URL: {url}\nSignature: {how} · deliver to: {h['target']} · source IPs: {ips} · {mode}\n"
                + (f"Only deliveries whose {w['field']} is {' / '.join(w['values'])} (or cannot be read) go to your Agent; "
                   "the rest are only logged." if w else "Every delivery goes to your Agent."))
    mode = "端到端加密（中继只转发密文）" if h.get("e2e") else "明文经过中继（只在内存，不存不看）"
    return (f"开一个常驻 Webhook「{h['name']}」（{h['preset']}）——长期公开入口，直到你撤销。\n"
            f"URL：{url}\n验签：{how} · 送到：{h['target']} · 来源 IP：{ips} · {mode}\n"
            + (f"只有 {w['field']} 为 {' / '.join(w['values'])}（或读不出这个字段）的投递会转给 Agent，其余只记日志。" if w else
               "收到的投递都会转给 Agent。"))


# ------------------------------------------------------------------ signature checks
def _hdr(meta: dict, name: str) -> str:
    v = (meta.get("hd") or {}).get(name.lower())
    return v if isinstance(v, str) else ""


def _eq(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8", "replace"), b.encode("utf-8", "replace"))


def verify(h: dict, keys: list[bytes], meta: dict, body: bytes, now: float | None = None) -> tuple[bool, str, list]:
    """(ok, why, dedupe keys). why: "" | signature | stale | method. Keys: [] when the check failed; a delivery is a duplicate
    when ANY of its keys was seen (review H3: an unsigned id header alone never makes a replay new)."""
    now = time.time() if now is None else now
    a = h["auth"]
    kind = a["kind"]
    m = meta.get("m")
    if m not in ("POST", "PUT") and not (kind == "token" and m in ("GET", "HEAD")):
        return False, "method", []
    if not keys:
        return False, "signature", []
    if kind == "stripe":
        parts = [p.split("=", 1) for p in _hdr(meta, "Stripe-Signature").split(",") if "=" in p]
        t = next((v for k, v in parts if k.strip() == "t"), "")
        sigs = [v.strip() for k, v in parts if k.strip() == "v1"]
        if not t.isdigit() or not sigs:
            return False, "signature", []
        msg = t.encode() + b"." + body
        if not any(_eq(hmac.new(k, msg, hashlib.sha256).hexdigest(), s) for k in keys for s in sigs):
            return False, "signature", []
        if abs(now - int(t)) > TOLERANCE:
            return False, "stale", []
        return True, "", ["stripe:" + _json_id(body), "body:" + hashlib.sha256(body).hexdigest()]
    if kind == "github":
        got = _hdr(meta, "X-Hub-Signature-256")
        if not got.startswith("sha256=") or not any(
                _eq("sha256=" + hmac.new(k, body, hashlib.sha256).hexdigest(), got) for k in keys):
            return False, "signature", []
        # the delivery header is not signed: the signed body decides (GitHub payloads differ per event)
        return True, "", ["body:" + hashlib.sha256(body).hexdigest()] + (
            ["id:" + _hdr(meta, "X-GitHub-Delivery")[:200]] if _hdr(meta, "X-GitHub-Delivery") else [])
    if kind == "hmac":
        got = _hdr(meta, a["header"]).strip()
        ts = _hdr(meta, a["ts_header"]).strip() if a.get("ts_header") else ""
        if a["signed"] == "ts.body" and not ts:
            return False, "signature", []
        msg = (ts.encode() + b"." + body) if a["signed"] == "ts.body" else body
        ok = False
        for k in keys:
            d = hmac.new(k, msg, ALGOS[a["algo"]]).digest()
            want = a["prefix"] + (d.hex() if a["encoding"] == "hex" else base64.b64encode(d).decode())
            ok = ok or _eq(want, got)
        if not ok:
            return False, "signature", []
        if a["signed"] == "ts.body":
            if not re.fullmatch(r"\d{9,13}", ts):
                return False, "stale", []
            tv = int(ts) / (1000 if len(ts) > 11 else 1)
            if abs(now - tv) > TOLERANCE:
                return False, "stale", []
            return True, "", ["ts:" + hashlib.sha256(ts.encode() + b"." + body).hexdigest()] + _id_keys(a, meta)
        # body-only signature: a replay of the same signed body is a duplicate for 7 days, whatever its id header says
        return True, "", ["body:" + hashlib.sha256(body).hexdigest()] + _id_keys(a, meta)
    if kind == "bearer":
        got = _hdr(meta, a["header"]).strip()
        if a["header"].lower() == "authorization":
            if not got.lower().startswith("bearer "):
                return False, "signature", []
            got = got[7:].strip()
        if not got or not any(_eq(k.decode("utf-8", "replace"), got) for k in keys):
            return False, "signature", []
        return True, "", _generic_key(a, meta, body, now)
    if kind == "token":
        got = meta.get("t") if isinstance(meta.get("t"), str) else ""
        if not got or not any(_eq(k.decode("utf-8", "replace"), got) for k in keys):
            return False, "signature", []
        return True, "", _generic_key(a, meta, body, now)
    return False, "signature", []


def _json_id(body: bytes) -> str:
    try:
        v = json.loads(body)
        if isinstance(v, dict) and isinstance(v.get("id"), str) and v["id"]:
            return v["id"][:128]
    except ValueError:
        pass
    return hashlib.sha256(body).hexdigest()


def _id_keys(a: dict, meta: dict) -> list:
    out = []
    for name in ([a["id_header"]] if a.get("id_header") else []) + list(ID_HEADERS):
        v = _hdr(meta, name).strip()
        if v:
            out.append("id:" + v[:200])
    return out[:3]


def _generic_key(a: dict, meta: dict, body: bytes, now: float) -> list:
    """bearer / URL token: the secret travels in every request, so there is no replay protection against whoever saw one (the
    spec says so); the sender's id header, else the same body within ten minutes (a quick retry; an empty ping every few
    minutes stays a new ping)."""
    return _id_keys(a, meta) or ["body:" + hashlib.sha256(body).hexdigest() + ":" + str(int(now // 600))]


def ip_ok(ip: str, allow: list[str]) -> bool:
    if not allow:
        return True
    try:
        a = ipaddress.ip_address((ip or "").strip())
    except ValueError:
        return False
    for n in allow:
        try:
            if a in ipaddress.ip_network(n, strict=False):
                return True
        except ValueError:
            continue
    return False


def sign_test(h: dict, key: bytes, body: bytes, now: float | None = None) -> tuple[dict, str]:
    """Headers (and the URL token) a real sender would send — `agentj hook test` and the tests."""
    now = int(time.time() if now is None else now)
    a, hd, tok = h["auth"], {"Content-Type": "application/json", "X-Request-Id": "test-" + secrets.token_hex(6)}, ""
    if a["kind"] == "stripe":
        hd["Stripe-Signature"] = f"t={now},v1=" + hmac.new(key, f"{now}.".encode() + body, hashlib.sha256).hexdigest()
    elif a["kind"] == "github":
        hd["X-Hub-Signature-256"] = "sha256=" + hmac.new(key, body, hashlib.sha256).hexdigest()
        hd["X-GitHub-Delivery"] = secrets.token_hex(8)
    elif a["kind"] == "hmac":
        msg = (str(now).encode() + b"." + body) if a["signed"] == "ts.body" else body
        d = hmac.new(key, msg, ALGOS[a["algo"]]).digest()
        hd[a["header"]] = a["prefix"] + (d.hex() if a["encoding"] == "hex" else base64.b64encode(d).decode())
        if a.get("ts_header"):
            hd[a["ts_header"]] = str(now)
    elif a["kind"] == "bearer":
        hd[a["header"]] = ("Bearer " if a["header"].lower() == "authorization" else "") + key.decode()
    elif a["kind"] == "token":
        tok = key.decode()
    return hd, tok


# ------------------------------------------------------------------ end-to-end encrypted delivery (RFC 9180, base mode)
_KEM_ID = b"KEM\x00\x20"
_SUITE_ID = b"HPKE\x00\x20\x00\x01\x00\x03"


def _lx(suite: bytes, salt: bytes, label: bytes, ikm: bytes) -> bytes:
    return hmac.new(salt or bytes(32), b"HPKE-v1" + suite + label + ikm, hashlib.sha256).digest()


def _le(suite: bytes, prk: bytes, label: bytes, info: bytes, n: int) -> bytes:
    """LabeledExpand for n ≤ 32 (one HKDF-Expand block is all this suite needs)."""
    li = n.to_bytes(2, "big") + b"HPKE-v1" + suite + label + info
    return hmac.new(prk, li + b"\x01", hashlib.sha256).digest()[:n]


def _raw(pub) -> bytes:
    return pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def _schedule(dh: bytes, enc: bytes, pk_r: bytes, info: bytes) -> tuple[bytes, bytes]:
    shared = _le(_KEM_ID, _lx(_KEM_ID, b"", b"eae_prk", dh), b"shared_secret", enc + pk_r, 32)
    ctx = b"\x00" + _lx(_SUITE_ID, b"", b"psk_id_hash", b"") + _lx(_SUITE_ID, b"", b"info_hash", info)
    secret = _lx(_SUITE_ID, shared, b"secret", b"")
    return _le(_SUITE_ID, secret, b"key", ctx, 32), _le(_SUITE_ID, secret, b"base_nonce", ctx, 12)


def seal_keypair() -> tuple[bytes, bytes]:
    """(private, public) raw 32-byte X25519 keys for one hook — its own, independent of every other key."""
    k = X25519PrivateKey.generate()
    return k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                           serialization.NoEncryption()), _raw(k.public_key())


def seal_kid(pub: bytes) -> str:
    return b64u(hashlib.sha256(b"agentj-hook-seal-kid\n" + pub).digest()[:6])


def seal(pub: bytes, hid: str, plaintext: bytes) -> bytes:
    """What a sender does (the docs' Python / Node examples are this function): enc ‖ ChaCha20-Poly1305(plaintext)."""
    e = X25519PrivateKey.generate()
    enc = _raw(e.public_key())
    key, nonce = _schedule(e.exchange(X25519PublicKey.from_public_bytes(pub)), enc, pub, SEAL_INFO + hid.encode())
    return enc + ChaCha20Poly1305(key).encrypt(nonce, plaintext, b"")


def unseal(privs: list[tuple[str, bytes]], hid: str, body: bytes, kid: str = "") -> bytes | None:
    """The plaintext, or None (wrong key, another hook's box, tampered, truncated). `kid` picks the key; without one every
    current key is tried (the old one stays valid through a rotation's grace)."""
    if len(body) < 32 + 16:
        return None
    enc, ct = body[:32], body[32:]
    for k_id, raw in privs:
        if kid and kid != k_id:
            continue
        try:
            sk = X25519PrivateKey.from_private_bytes(raw)
            key, nonce = _schedule(sk.exchange(X25519PublicKey.from_public_bytes(enc)), enc, _raw(sk.public_key()),
                                   SEAL_INFO + hid.encode())
            return ChaCha20Poly1305(key).decrypt(nonce, ct, b"")
        except (InvalidTag, ValueError):
            continue
    return None


def seal_header(meta: dict) -> tuple[bool, str]:
    """(sealed?, kid) from `X-AgentJ-Seal: v1; kid=…` — an unknown version counts as sealed with no usable key."""
    v = _hdr(meta, SEAL_HEADER).strip()
    if not v:
        return False, ""
    parts = [x.strip() for x in v.split(";")]
    if parts[0] != SEAL_V:
        return True, "?"
    kid = next((x[4:].strip() for x in parts[1:] if x.startswith("kid=")), "")
    return True, (kid if KID_RE.fullmatch(kid) else ("?" if kid else ""))


# ------------------------------------------------------------------ the store
class Store:
    def __init__(self, root: pathlib.Path | str, clock=time.time):
        self.dir = pathlib.Path(root) / "hooks"
        self.clock = clock
        self._doc: dict | None = None
        self.unsaved: set[str] = set()           # hooks revoked here whose record on disk does not say so yet (see `end`)

    # files ----------------------------------------------------------------
    def _mk(self, p: pathlib.Path) -> pathlib.Path:
        p.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(p, 0o700)
        return p

    def _write(self, p: pathlib.Path, obj) -> None:
        self._put(p, json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))

    def _put(self, p: pathlib.Path, raw: bytes) -> None:
        self._mk(p.parent)
        tmp = p.with_name(f".{p.name}.{os.getpid()}.{secrets.token_hex(3)}")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(raw)
            os.replace(tmp, p)
        except BaseException:
            with_suppress_unlink(tmp)
            raise

    @contextlib.contextmanager
    def whole(self, h: dict):
        """One change to `h`, saved completely or not at all: when a write inside fails, the record, its key files and its
        owner-channel registration are put back as they were and the error goes on. No `await` inside."""
        off = self.dir / "owner-off.log"
        before, files = copy.deepcopy(h), {p: _bytes(p) for p in (self._key_path(h["id"]), self._seal_path(h["id"]), off)}
        try:
            yield
        except BaseException:
            h.clear()
            h.update(before)
            proof = (before.get("owner") or {}).get("proof") if isinstance(before.get("owner"), dict) else None
            line = (json.dumps(proof.get("rid")) + "\n").encode() if isinstance(proof, dict) else None
            log, now = files.pop(off), _bytes(off)
            if line and now and log is not False and line not in (log or b""):     # only the line this change wrote goes
                if now.startswith(log or b"") and line.startswith(now[len(log or b""):]):     # last in the log, maybe cut short
                    with contextlib.suppress(OSError):        # shortening needs no space, so it works on the full disk too
                        off.unlink(missing_ok=True) if log is None else os.truncate(off, len(log))
                else:
                    files[off] = now.replace(line, b"")
            for p, raw in files.items():
                if raw is False or _bytes(p) == raw:
                    continue
                with contextlib.suppress(OSError):
                    if raw:
                        self._put(p, raw)
                    else:
                        p.unlink()
            raise

    def _read(self, p: pathlib.Path, default):
        try:
            with open(p, encoding="utf-8") as f:
                v = json.load(f)
            return v if isinstance(v, type(default)) else default
        except (OSError, ValueError):
            return default

    @property
    def doc(self) -> dict:
        if self._doc is None:
            d = self._read(self.dir / "hooks.json", {})
            d.setdefault("v", 1)
            if not isinstance(d.get("hooks"), dict):
                d["hooks"] = {}
            if not isinstance(d.get("usage"), dict):
                d["usage"] = {"day": "", "n": 0}
            if not isinstance(d.get("triage"), dict):
                d["triage"] = {}
            self._doc = d
            for mark in (self.dir / "secrets").glob("*.revoked"):      # the last run could not save these: still revoked
                h = d["hooks"].get(mark.name.removesuffix(".revoked"))
                if isinstance(h, dict) and h.get("state") in ("active", "pending"):
                    h["state"], h["ended"] = "revoked", round(self.clock())
                    self.unsaved.add(h["id"])
                else:
                    with_suppress_unlink(mark)
        return self._doc

    def save(self) -> None:
        """Every record, in one write. It also completes a revocation an earlier write could not save."""
        late = [h for hid in sorted(self.unsaved) if (h := self.doc["hooks"].get(hid))]
        for h in late:
            with self.whole(h):                  # a registration that cannot be voided now is voided by the next save
                self.void_owner(h, "revoked")
        for h in self.doc["hooks"].values():
            if h.get("owner") and (not isinstance(h["owner"], dict) or h["owner"].get("binding") != self.owner_binding(h)):
                self.void_owner(h, "changed")
        self._write(self.dir / "hooks.json", self.doc)
        self.unsaved.clear()
        for h in late:
            with_suppress_unlink(self._mark_path(h["id"]))
            self._ended(h["id"])

    def owner_binding(self, h: dict) -> str:
        """R-0081: the hook's identity, sender-facing configuration, delivery key pair and current secret (one-way tag)."""
        cur = str(self._read(self._key_path(h["id"]), {}).get("cur") or "")
        tag = hashlib.sha256(b"agentj-owner-channel-key\n" + cur.encode()).hexdigest()
        return hashlib.sha256(json.dumps([{k: h.get(k) for k in OWNER_FIELDS}, tag], sort_keys=True,
                                         ensure_ascii=False).encode()).hexdigest()

    def void_owner(self, h: dict | None, why: str) -> bool:
        o = h.pop("owner", None) if h else None
        if not o:
            return False
        rid = o.get("proof", {}).get("rid") if isinstance(o, dict) and isinstance(o.get("proof"), dict) else None
        if isinstance(rid, str):
            fd = os.open(self._mk(self.dir) / "owner-off.log", os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0), 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as f:
                f.write(json.dumps(rid) + "\n")
        h["owner_off"] = {"at": round(self.clock()), "why": why}
        return True

    def owner_revoked(self, rid) -> bool:
        try:
            with open(self.dir / "owner-off.log", encoding="utf-8") as f:
                return json.dumps(rid) + "\n" in f
        except FileNotFoundError:
            return False
        except OSError:
            return True

    # hooks ----------------------------------------------------------------
    def get(self, hid) -> dict | None:
        h = self.doc["hooks"].get(hid) if isinstance(hid, str) else None
        if h and h["state"] in ("active", "pending") and h.get("expires") and h["expires"] <= self.clock():
            self.end(h, "expired")
        return h

    def live(self) -> list[dict]:
        return [h for h in (self.get(k) for k in list(self.doc["hooks"])) if h and h["state"] in ("active", "pending")]

    def all(self) -> list[dict]:
        self.live()
        return sorted(self.doc["hooks"].values(), key=lambda h: (h["state"] not in ("active", "pending"),
                                                                  h["life"] != "resident", -h["created"]["at"]))

    def find(self, ref) -> dict | None:
        """An id, or a unique name / id prefix among live hooks."""
        if not isinstance(ref, str) or not ref:
            return None
        if ref in self.doc["hooks"]:
            return self.get(ref)
        for rows in (self.live(), self.half_revoked()):
            hit = [h for h in rows if h["id"].startswith(ref) or h["name"] == ref]
            if hit:
                return hit[0] if len(hit) == 1 else None
        return None

    def half_revoked(self) -> list[dict]:
        """Revoked and refusing everything, but not on disk yet: never shown as simply gone."""
        return [h for hid in sorted(self.unsaved) if (h := self.doc["hooks"].get(hid))]

    def room(self, h: dict, new: bool = True) -> None:
        """Is there a place for `h`: a hook to add, or (new=False) one already on the list that turns resident."""
        live = self.live()
        if new and len(live) >= HOOKS_MAX:
            raise HookError("quota_hooks", str(HOOKS_MAX))
        if h["life"] == "resident" and sum(1 for x in live if x["life"] == "resident") >= RESIDENT_MAX:
            raise HookError("quota_resident", str(RESIDENT_MAX))

    def add(self, h: dict, key: bytes) -> None:
        self.room(h)
        try:
            self.set_key(h["id"], key)
            if h.get("e2e"):
                self.new_seal(h)
            self.doc["hooks"][h["id"]] = h
            self.save()
        except BaseException:
            self.doc["hooks"].pop(h["id"], None)
            with contextlib.suppress(OSError):
                self.drop_key(h["id"])
            raise

    def end(self, h: dict, state: str) -> None:
        """A revocation is never taken back: when it cannot be saved the hook stays revoked here, its secret is gone, it is
        listed in `unsaved` (the next save that works completes it) and the error goes on."""
        h["state"], h["ended"] = state, round(self.clock())
        if state != "revoked":
            self.void_owner(h, state)
            self.drop_key(h["id"])
            self.save()
            return self._ended(h["id"])
        self.unsaved.add(h["id"])
        self._retire(h["id"])
        try:
            self.save()
        except OSError:
            self._ended(h["id"])
            raise

    def _ended(self, hid: str) -> None:
        cb = self.__dict__.get("on_end")      # 0304 A3 F8: HookService revokes this hook's automation send grants
        if callable(cb):
            cb(hid)

    def _mark_path(self, hid: str) -> pathlib.Path:
        return self.dir / "secrets" / f"{hid}.revoked"

    def _retire(self, hid: str) -> None:
        """Take a revoked hook's secrets away before its record is saved, leaving an empty `<id>.revoked` that tells the next
        start. The key file is renamed and emptied, which needs no room on a full disk. Never raises."""
        key, mark = self._key_path(hid), self._mark_path(hid)
        try:
            os.replace(key, mark)
        except OSError:                          # no key file (an external assistant), or it cannot be renamed
            with contextlib.suppress(OSError):
                self._mk(mark.parent)
                os.close(os.open(mark, os.O_WRONLY | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600))
        with contextlib.suppress(OSError):
            os.truncate(mark, 0)
        for p in (key, self._seal_path(hid)):
            with_suppress_unlink(p)

    # secrets --------------------------------------------------------------
    def _key_path(self, hid: str) -> pathlib.Path:
        return self.dir / "secrets" / f"{hid}.json"

    def set_key(self, hid: str, key: bytes, grace: int = 0) -> None:
        old = self._read(self._key_path(hid), {})
        now = self.clock()
        rec = {"cur": b64u(key), "old": None, "old_until": None}
        if grace and old.get("cur"):
            rec.update(old=old["cur"], old_until=round(now + grace))
        self._write(self._key_path(hid), rec)
        if self.void_owner(self.doc["hooks"].get(hid), "secret"):
            self.save()

    def keys(self, hid: str) -> list[bytes]:
        rec = self._read(self._key_path(hid), {})
        out = []
        try:
            if rec.get("cur"):
                out.append(unb64u(rec["cur"]))
            if rec.get("old") and (rec.get("old_until") or 0) > self.clock():
                out.append(unb64u(rec["old"]))
        except ValueError:
            return []
        return out

    def drop_key(self, hid: str) -> None:
        for p in (self._key_path(hid), self._seal_path(hid)):
            try:
                p.unlink()
            except FileNotFoundError:
                pass

    def _seal_path(self, hid: str) -> pathlib.Path:
        return self.dir / "secrets" / f"{hid}.seal.json"

    def new_seal(self, h: dict, grace: int = 0) -> None:
        """A fresh delivery key pair for an end-to-end hook (create, `--encrypt`, `rotate --enc-key`). The private half goes
        to secrets/<id>.seal.json (the old one kept for `grace` s, kid included); the public half is on the hook."""
        priv, pub = seal_keypair()
        self.void_owner(h, "enc_key")
        old = self._read(self._seal_path(h["id"]), {})
        rec = {"cur": b64u(priv), "kid": seal_kid(pub), "old": None, "old_kid": None, "old_until": None}
        if grace and old.get("cur"):
            rec.update(old=old["cur"], old_kid=old.get("kid"), old_until=round(self.clock() + grace))
        self._write(self._seal_path(h["id"]), rec)
        h["seal"] = {"pub": b64u(pub), "kid": rec["kid"]}

    def drop_seal(self, h: dict) -> None:
        with_suppress_unlink(self._seal_path(h["id"]))
        h["seal"] = None

    def seal_keys(self, hid: str) -> list[tuple[str, bytes]]:
        rec = self._read(self._seal_path(hid), {})
        if rec.get("old") and (rec.get("old_until") or 0) <= self.clock():
            rec.update(old=None, old_kid=None, old_until=None)
            self._write(self._seal_path(hid), rec)
        out = []
        try:
            if rec.get("cur"):
                out.append((str(rec.get("kid") or ""), unb64u(rec["cur"])))
            if rec.get("old") and (rec.get("old_until") or 0) > self.clock():
                out.append((str(rec.get("old_kid") or ""), unb64u(rec["old"])))
        except ValueError:
            return []
        return out

    # dedupe ---------------------------------------------------------------
    @staticmethod
    def _k(key: str) -> str:
        return hashlib.sha256(key.encode()).hexdigest()[:32]

    def seen_any(self, hid: str, keys: list) -> bool:
        d = self._read(self.dir / "seen" / f"{hid}.json", {})
        now = self.clock()
        return any(now - d.get(self._k(k), -1e18) < KEEP for k in keys)

    def remember(self, hid: str, keys: list) -> None:
        p = self.dir / "seen" / f"{hid}.json"
        now = self.clock()
        d = {a: t for a, t in self._read(p, {}).items() if now - t < KEEP}
        for k in keys:
            d[self._k(k)] = round(now)
        if len(d) > SEEN_MAX:
            for a in sorted(d, key=d.get)[:len(d) - SEEN_MAX]:
                del d[a]
        self._write(p, d)

    def seen(self, hid: str, key: str) -> bool:
        """True = already seen (a duplicate); otherwise the key is recorded."""
        if self.seen_any(hid, [key]):
            return True
        self.remember(hid, [key])
        return False

    # quota ----------------------------------------------------------------
    def take_day(self, hid: str | None = None) -> bool:
        u = self.doc["usage"]
        day = time.strftime("%Y-%m-%d", time.localtime(self.clock()))
        if u.get("day") != day:
            u["day"], u["n"], u["per"] = day, 0, {}
        per = u.setdefault("per", {})
        if u["n"] >= DAY_MAX or (hid and per.get(hid, 0) >= HOOK_DAY_MAX):
            return False
        u["n"] += 1
        if hid:
            per[hid] = per.get(hid, 0) + 1
        return True

    def used_today(self) -> int:
        u = self.doc["usage"]
        return u.get("n", 0) if u.get("day") == time.strftime("%Y-%m-%d", time.localtime(self.clock())) else 0

    def refund_day(self, hid: str, day: str) -> None:
        u = self.doc["usage"]
        if u["day"] == day:
            u["n"] -= 1
            u["per"][hid] -= 1

    # deliveries -----------------------------------------------------------
    def put_delivery(self, hid: str, meta: dict, body: bytes, result: str, h: dict | None = None,
                     skip: dict | None = None) -> dict:
        did = "d" + secrets.token_hex(6)
        try:
            text, enc = body.decode("utf-8"), "utf8"
        except UnicodeDecodeError:
            text, enc = base64.b64encode(body).decode(), "base64"
        drop = {"authorization", "stripe-signature", "x-hub-signature-256", "x-hub-signature"}
        if h and (h.get("auth") or {}).get("header"):
            drop.add(h["auth"]["header"].lower())
        heads = {k: v for k, v in (meta.get("hd") or {}).items() if k not in drop}
        rec = {"id": did, "hook": hid, "at": round(self.clock(), 3), "method": meta.get("m"), "headers": heads,
               "query": str(meta.get("q") or "")[:2048], "enc": enc, "body": text, "bytes": len(body), "result": result,
               "sealed": bool(meta.get("sealed")), **({"skip": skip} if skip else {})}
        self._write(self.dir / "deliveries" / hid / f"{did}.json", rec)
        return rec

    def delivery(self, did: str) -> dict | None:
        if not isinstance(did, str) or not DELIVERY_RE.fullmatch(did):
            return None
        for p in (self.dir / "deliveries").glob(f"*/{did}.json"):
            return self._read(p, {}) or None
        return None

    def deliveries(self, hid: str | None = None, limit: int = 50) -> list[dict]:
        base = self.dir / "deliveries"
        paths = list((base / hid).glob("d*.json")) if hid else list(base.glob("*/d*.json"))
        rows = []
        for p in paths:
            try:
                rows.append((p.stat().st_mtime, p))
            except OSError:
                continue
        out = []
        for _, p in sorted(rows, reverse=True)[:limit]:
            r = self._read(p, {})
            if r:
                out.append({k: r.get(k) for k in ("id", "hook", "at", "method", "bytes", "result")}
                           | {"triage": self.doc["triage"].get(r.get("id"))} | ({"skip": r["skip"]} if r.get("skip") else {}))
        return out

    def put_refusal(self, hid: str | None, method: str, status: int, why: str, at: float | None = None) -> None:
        """Bounded metadata only. Unknown ids are intentionally not stored: no ownership can be established."""
        if not isinstance(hid, str) or not ID_RE.fullmatch(hid) or not self.get(hid):
            return
        if why not in {"ip", "plain", "seal", "signature", "stale", "replay", "method", "quota",
                       "rate", "too_big", "paused", "stopped", "gone", "slow", "offline", "not_found"}:
            why = "refused"
        method = method if method in {"POST", "PUT", "GET", "HEAD", "OPTIONS"} else "OTHER"
        did = "d" + secrets.token_hex(6)
        rec = {"id": did, "hook": hid, "at": round(at if at is not None else self.clock(), 3),
               "method": method, "bytes": 0, "result": "refused " + why, "status": status}
        self._write(self.dir / "deliveries" / hid / f"{did}.json", rec)

    def log_refusal(self, h: dict, why: str, method: str = "POST", status: int = 401) -> None:
        """Count the refusal and keep a metadata-only owner-visible record."""
        self.put_refusal(h["id"], method, status, why)
        now = self.clock()
        h["last"] = {"at": round(now), "result": why}
        f = h.setdefault("fails", {"w": round(now), "n": 0})
        if now - f["w"] >= 3600:
            f.update(w=round(now), n=0, warned=False)
        f["n"] += 1
        self.save()

    def prune(self) -> None:
        now = self.clock()
        for hid, h in list(self.doc["hooks"].items()):
            if h["state"] in ("active", "pending") or not h.get("ended"):
                continue
            for p in (self._key_path(hid), self._seal_path(hid)):      # made by a `rotate` of an ended hook on an older host:
                with_suppress_unlink(p)                                # nothing reads it. A file with no record is left alone
            if now - h["ended"] >= KEEP:
                del self.doc["hooks"][hid]
                shutil.rmtree(self.dir / "deliveries" / hid, ignore_errors=True)
                with_suppress_unlink(self.dir / "seen" / f"{hid}.json")
        base = self.dir / "deliveries"
        for p in base.glob("*/d*.json"):
            try:
                if now - p.stat().st_mtime >= KEEP:
                    p.unlink()
            except OSError:
                continue
        live_ids = {r for r in self.doc["triage"] if (self.delivery(r) is not None)}
        self.doc["triage"] = {k: v for k, v in self.doc["triage"].items() if k in live_ids}
        self.save()


def _bytes(p: pathlib.Path) -> bytes | bool | None:
    """None = no such file, False = there but unreadable."""
    try:
        return p.read_bytes()
    except FileNotFoundError:
        return None
    except OSError:
        return False


def with_suppress_unlink(p: pathlib.Path) -> None:
    try:
        p.unlink()
    except OSError:
        pass


# ------------------------------------------------------------------ what the main Agent reads
def input_source(h: dict, rec: dict, test: bool = False) -> dict:
    """Display the trigger, separate from the Agent envelope; never an authority source."""
    body = rec.get("body") or "" if rec.get("enc") == "utf8" else f"(binary payload, {rec.get('bytes', 0)} bytes)"
    source = {"k": "agent", "via": "hook", "name": h["name"] + ("（测试 / test）" if test else ""),
              "text": privacy.owner_text(body)}
    hid = h.get("id")
    if isinstance(hid, str) and ID_RE.fullmatch(hid):
        source["trigger"] = {"kind": "webhook", "ref": hid, "reason": "test" if test else "event"}
    return source


def inert(text: str) -> str:
    """Outside text inside the envelope (review M5): no format / bidi characters, and no `<<<` / `>>>` left at all."""
    import unicodedata
    text = "".join(c for c in unicodedata.normalize("NFKC", str(text)) if unicodedata.category(c) != "Cf")
    while ">>>" in text or "<<<" in text:
        text = text.replace(">>>", "> > >").replace("<<<", "< < <")
    return text


def body_preview(rec: dict) -> str:
    """The delivery's body as text for the envelope: UTF-8 as written (JSON pretty, cut), binary named only; credentials
    masked (privacy.owner_text); `>>>` broken up so the payload cannot close the envelope."""
    if rec.get("enc") != "utf8":
        return f"(二进制载荷 / binary payload, {rec.get('bytes')} bytes)"
    text = rec.get("body") or ""
    try:
        v = json.loads(text)
        text = json.dumps(v, ensure_ascii=False, indent=1)
    except ValueError:
        pass
    if len(text) > PREVIEW_MAX:
        text = text[:PREVIEW_MAX] + f"\n…（截断 / cut; 全文 / full: agentj hook logs {rec['hook'][:8]} --show {rec['id']}）"
    return inert(privacy.owner_text(text))


def envelope(lang: str, h: dict, rec: dict, where: str, more: int = 0, test: bool = False, *, routine: bool = False) -> str:
    """The system notice the main Agent gets for every accepted delivery (AGENTJ-HOOKS-SPEC §1)."""
    name = inert(h["name"])
    # Keep the description inside this delivery even in a mixed batch.
    note = h.get("note") or ""
    if note:
        note = " ".join(privacy.owner_text(inert(note), mask_access_codes=True).split())
        note = f"Purpose and scope: {note}. " if lang == "en" else f"用途和范围：{note}。"
    body = body_preview(rec)
    ctype = re.sub(r"[^\w.+/;= -]", "", str((rec.get("headers") or {}).get("content-type", "")))[:60].replace("webhook", "")
    if rec.get("sealed"):
        ctype = "e2e"               # the outer type described the ciphertext
    tag = rec["id"]                 # the closing marker names this delivery: text cannot guess-close another one
    if routine:
        head = (f"[Agent J webhook] Hook 「{name}」 received {tag}. {note}"
                "Routine success queued for the 21:00 digest. No individual reply is needed."
                if lang == "en" else f"〔Agent J Webhook〕hook「{name}」收到投递 {tag}。{note}"
                "例行成功已列入 21:00 摘要，无需单独回复。")
        return f"{head}\n\n<<<webhook {tag} {ctype}\n{body}\nwebhook {tag}>>>"
    silent = "〔静默消息〕"
    if lang == "en":
        head = (f"[Agent J webhook] Hook 「{name}」 ({h['preset']}, "
                f"{h['life']}) received a {'TEST ' if test else ''}delivery {rec['id']}; {where}. "
                + (f"{more} more arrived in the last minute; this is the newest. " if more else "")
                + note
                + "For business decisions give options A / B / C and your recommendation; spam or a probe → record "
                  "`agentj hook triage " + rec["id"] + " spam --why …`. Give a plain-language receipt: success → a short summary + FYI, no action needed; "
                  "failure → the problem and who is actually assigned to investigate, or the next step; needs the owner → say exactly what they must do. "
                  "Do not claim work was assigned unless it really was. Only pure noise or spam may end with " + silent)
        return f"{head}\n\n<<<webhook {tag} {ctype}\n{body}\nwebhook {tag}>>>"
    head = (f"〔Agent J Webhook〕hook「{name}」（{h['preset']}，{h['life']}）"
            f"收到{'一条测试' if test else '一条'}投递 {rec['id']}；{where}。"
            + (f"过去一分钟又来了 {more} 条，这是最新一条。" if more else "")
            + note
            + "业务取舍列 A/B/C 并推荐；垃圾或探测 → 记录 `agentj hook triage " + rec["id"]
            + " spam --why …`。必须给一条人话回执：成功→简短总结＋FYI，无需处理；"
              "失败→问题＋实际安排谁检查或下一步；需要主人→明确要他做什么。没有真正派单不要声称已安排。仅纯噪音或垃圾才可只回 " + silent)
    return f"{head}\n\n<<<webhook {tag} {ctype}\n{body}\nwebhook {tag}>>>"


def owner_text(lang: str, h: dict, rec: dict, test: bool = False) -> str:
    """The phone page / Telegram line for target `owner`: the hook's name + a short masked preview."""
    body = body_preview(rec)
    if len(body) > 600:
        body = body[:600] + "…"
    mark = ("（测试）" if lang != "en" else " (test)") if test else ""
    return wire.well_formed(f"**Webhook · {inert(h['name'])}{mark}**\n\n{body}")
