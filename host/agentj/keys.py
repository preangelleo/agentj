"""P352: 「模型和 API Key」 — the owner's key manager on the phone (keys_get / keys_op / keys_set).

The host key file is `provider_runtime.env_path()` (the service EnvironmentFile, 0600 — the same file the provider key card
writes). The page lists catalog vendors (「基座模型」) and every other secret-looking NAME in that file (「第三方 API Key」):
names, set / not set, at most the last 4 characters of a long value — never the value.

- Copy / Delete need a passkey assertion (UP + UV) over `passkey.elevate_challenge(channel, device, page token, "key_"+op, n,
  sha256("agentjarvis-keys-v1\\n" op "\\n" name))`; `n` is a host one-time nonce of that page token (cleared on the first
  attempt, a fresh one in every reply). A device without a passkey is refused (`no_passkey`): there is no fallback.
- Copy sends the value to THAT session only (inside the Noise session); Delete rewrites the file without the NAME line
  (temp + rename, 0600, every other line verbatim).
- Edit / Add open the ordinary elevate secret card (its 同意 already needs Face ID when the device has a passkey): the
  value never passes through the Agent.
- Every copy / delete / set request is one line in `elevate.log` — name, op, result, device; never the value or its tail.
- P362 (backlog #71): rows also say where else on this computer a NAME already is (keys_found.py: environment.d, the
  systemd user environment, the owner's `api_keys.extra_env_files`) — source label, at most a tail, whether it equals the
  managed value; never a value. 「收进 Agent J 管理」 = op "import" (same Face ID, digest over NAME + source id + keep /
  comment): the value is copied into the key file on the computer, the old source kept or (owner's choice) commented out.
  The Claude / Codex sign-in rows say which login the harness really uses (keys_found.claude_active / codex_active).
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import pathlib
import re
import secrets
import shlex
import time
from collections import OrderedDict

from . import elevate, passkey, wire

CTX = "agentjarvis-keys-v1"
PHONE_TYPES = ("keys_get", "keys_op", "keys_set")
OPS = ("copy", "delete", "import", "move", "unify")
NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
THIRD_RE = re.compile(r".*(KEY|TOKEN|SECRET|PASSWORD|PASS)$", re.I)
THIRD_SKIP = ("AGENTJ_", "AGENTJARVIS_")
TAIL_MIN = 24                 # a tail of 4 only for values at least this long
TOKENS_PER_DEVICE = 4
THIRD_MAX = 200
_HEX32 = re.compile(r"[0-9a-f]{32}")
_HEX16 = re.compile(r"[0-9a-f]{16}")

# (id, {zh, en}, [(type, NAME)]) — type: oauth (status only) · sub (subscription / plan key) · key (pay-as-you-go)
CATALOG = (
    ("jev", {"zh": "Jev · 安全审核", "en": "Jev · Safety review"}, (("key", "TYPESAFE_API_KEY"), ("key", "OPENROUTER_API_KEY"))),
    ("anthropic", {"zh": "Anthropic · Claude", "en": "Anthropic · Claude"},
     (("oauth", "claude"), ("sub", "CLAUDE_CODE_OAUTH_TOKEN"), ("key", "ANTHROPIC_API_KEY"))),
    ("openai", {"zh": "OpenAI · Codex", "en": "OpenAI · Codex"}, (("oauth", "codex"), ("key", "OPENAI_API_KEY"))),
    ("ark", {"zh": "火山方舟", "en": "Volcano Ark"}, (("sub", "ARK_AGENT_PLAN_API_KEY"), ("sub", "ARK_CODING_PLAN_API_KEY"),
                                                    ("key", "ARK_API_KEY"))),
    ("bailian", {"zh": "阿里云百炼 · 千问", "en": "Alibaba Bailian · Qwen"},
     (("sub", "BAILIAN_TOKEN_PLAN_API_KEY"), ("key", "DASHSCOPE_API_KEY"))),
    ("kimi", {"zh": "Kimi (Moonshot)", "en": "Kimi (Moonshot)"}, (("sub", "KIMI_API_KEY"), ("key", "MOONSHOT_API_KEY"))),
    ("deepseek", {"zh": "DeepSeek", "en": "DeepSeek"}, (("key", "DEEPSEEK_API_KEY"),)),
    ("zhipu", {"zh": "智谱 GLM", "en": "Zhipu GLM"}, (("key", "ZHIPU_API_KEY"),)),
    ("minimax", {"zh": "MiniMax", "en": "MiniMax"}, (("key", "MINIMAX_API_KEY"),)),
    ("agentsrelay", {"zh": "AgentsRelay", "en": "AgentsRelay"},
     (("key", "AGENTSRELAY_OPENAI_KEY"), ("key", "AGENTSRELAY_CLAUDE_KEY"))),
    ("google", {"zh": "Google Gemini", "en": "Google Gemini"}, (("key", "GEMINI_API_KEY"),)),
    ("siliconflow", {"zh": "硅基流动", "en": "SiliconFlow"}, (("key", "SILICONFLOW_CN_API_KEY"),)),
    # P0389: the names `agentj provider add tianyi|teleai` reads (opencode_provider.KNOWN, {env:<ID>_API_KEY})
    ("tianyi", {"zh": "天翼云 TokenHub · 天翼 AI", "en": "China Telecom Tianyi Cloud TokenHub"}, (("key", "TIANYI_API_KEY"),)),
    ("teleai", {"zh": "天翼AI开放平台 · 星辰大模型", "en": "TeleAI · TeleChat"}, (("key", "TELEAI_API_KEY"),)),
)
CATALOG_NAMES = frozenset(n for _, _, rows in CATALOG for t, n in rows if t != "oauth")
# The env names a harness itself reads (best effort, for `in_use`).
HARNESS_NAMES = {"claude": ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN"),
                 "codex": ("CODEX_API_KEY", "OPENAI_API_KEY", "AGENTSRELAY_OPENAI_KEY")}


def env_path() -> str:
    from . import provider_runtime
    return provider_runtime.env_path()


def digest(op: str, name: str, extra: str | None = None) -> str:
    return hashlib.sha256((f"{CTX}\n{op}\n{name}" + (f"\n{extra}" if extra else "")).encode()).hexdigest()


def import_extra(src: str, keep: bool, fp: str) -> str:
    """P362: what an import's Face ID also signs — which source, keep or comment out the old lines, and which exact value
    (keys_found.fingerprint, as listed): a value changed after the owner looked is refused."""
    return src + "\n" + ("keep" if keep else "comment") + "\n" + fp


def importable(name: str) -> bool:
    """The names the page itself offers: a catalog key or a secret-looking third-party name (never AGENTJ_* / LD_PRELOAD …)."""
    if name == "BAILIAN_CODING_PLAN_API_KEY":
        return False
    return name in CATALOG_NAMES or (bool(THIRD_RE.fullmatch(name)) and not name.upper().startswith(THIRD_SKIP))


def kind(op: str) -> str:
    return "key_" + op


# ---------------------------------------------------------------- the key file (names; a value only for copy)
_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$")


def _unquote(v: str) -> str | None:
    try:
        parts = shlex.split(v, comments=False)
    except ValueError:
        return None
    if len(parts) == 1:
        return parts[0]
    return "" if not parts else None


def read_env(path: str | None = None) -> dict:
    """NAME → value (the last assignment wins, as systemd). Never through a symlink. Missing file → {}."""
    p = path or env_path()
    try:
        fd = os.open(p, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return {}
    out: dict = {}
    with os.fdopen(fd, "r", encoding="utf-8", errors="replace") as f:
        for line in f.read().splitlines():
            m = _LINE.match(line)
            if not m:
                continue
            v = _unquote(m.group(2).strip())
            if v is not None:
                out[m.group(1)] = v
    return out


def delete_name(name: str, path: str | None = None) -> bool:
    """Rewrite the file without every `NAME=` / `export NAME=` line; everything else byte for byte; 0600; temp + rename.
    → False when the name is not there (nothing written)."""
    p = pathlib.Path(path or env_path())
    if p.is_symlink():
        raise elevate.Refused("dest", "the key file is a symlink")
    try:
        old = p.read_text("utf-8")
    except FileNotFoundError:
        return False
    pat = re.compile(r"^\s*(?:export\s+)?" + re.escape(name) + r"\s*=")
    lines = old.splitlines(keepends=True)
    keep = [ln for ln in lines if not pat.match(ln)]
    if len(keep) == len(lines):
        return False
    tmp = p.with_name("." + p.name + ".agentj-" + secrets.token_hex(4))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("".join(keep))
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    os.chmod(p, 0o600)
    return True


# ---------------------------------------------------------------- the listing
def in_use_names(host, environ: dict | None = None) -> set:
    """Claude / Codex (P362): the one name the harness really authenticates with under `environ`; OpenCode: the current
    provider's key name (best effort)."""
    cfg = getattr(host, "agent_cfg", None) or {}
    k = cfg.get("kind")
    if k in HARNESS_NAMES:
        from . import keys_found as kf
        env = dict(os.environ) if environ is None else environ
        n = (kf.claude_active if k == "claude" else kf.codex_active)(env)[1]
        return {n} if n else set()
    if k == "opencode":
        model = cfg.get("model")
        if isinstance(model, str) and "/" in model:
            from . import provider_runtime
            with contextlib.suppress(Exception):
                n = provider_runtime.key_name(model.split("/", 1)[0])
                if n:
                    return {n}
    return set()


def _login_state(which: str, environ=None) -> str:
    from . import harness
    try:
        r = harness.claude_login(environ) if which == "claude" else harness.codex_login()
    except Exception:  # noqa: BLE001 — a status hint only
        return "out"
    return "in" if r[0] in ("ok", "env") else "out"


def _found(name: str, v: str, srcs: list, live: dict, tid: str | None = None) -> list:
    """P362: where else NAME is on this computer — {src, tail?, same? (equals the managed value), live? (the running service
    uses exactly this copy, the key file has none equal)}. Never a value."""
    from . import keys_found as kf
    out = []
    for s in srcs:
        w = s["values"].get(name)
        if not w:
            continue
        f = {"src": s["id"]}
        if len(w) >= TAIL_MIN:
            f["tail"] = w[-4:]
        if v:
            f["same"] = kf.same(v, w)
        if live.get(name) and kf.same(live[name], w) and not (v and kf.same(v, live[name])):
            f["live"] = True
        if tid and not v and importable(name):
            f["fp"] = kf.fingerprint(tid, name, s["id"], w)
        out.append(f)
    return out[:kf.MAX_FOUND]


def _row(typ: str, name: str, env: dict, used: set, srcs: list = (), live: dict | None = None, tid: str | None = None) -> dict:
    v = env.get(name) or ""
    row = {"type": typ, "name": name, "set": bool(v)}
    if v and len(v) >= TAIL_MIN:
        row["tail"] = v[-4:]
    found = _found(name, v, srcs, live or {}, tid)
    if found:
        row["found"] = found
    if (v or found) and name in used:
        row["in_use"] = True
    return row


def _use(which: str, env: dict, live: dict, srcs: list) -> dict:
    """P362: which login the harness really uses (after the key file is applied) — {use, use_name?, use_src?, pending?}."""
    from . import keys_found as kf
    fn = kf.claude_active if which == "claude" else kf.codex_active
    eff = {**live, **env}
    use, name = fn(eff)
    m = {"use": use}
    if name:
        m["use_name"] = name
        if env.get(name):
            m["use_src"] = "agentj"
        else:
            hit = next((s["id"] for s in srcs if s["values"].get(name) and eff.get(name)
                        and kf.same(s["values"][name], eff[name])), None)
            if hit:
                m["use_src"] = hit
    if fn(live) != (use, name):
        m["pending"] = True                         # the key file changed since the service started: after a restart
    return m


def scan(host, path: str | None = None, tid: str | None = None) -> dict:
    """{base, third, src} — blocking (file reads, login probes): call it in a thread. `tid` (the page token) → each
    importable found copy carries its value fingerprint."""
    from . import keys_found as kf
    managed = path or env_path()
    env = read_env(managed)
    try:
        srcs = kf.sources(host, managed)
    except Exception:  # noqa: BLE001 — a scan problem never takes the managed keys off the page
        srcs = []
    from . import claude_auth
    from .service_runtime import CLAUDE_API_NAMES
    selected = claude_auth.subscription_selected(host.st.root)
    live = dict(os.environ)
    claude_live = claude_auth.subscription_environment(live, host.st.root) if selected else live
    claude_saved = {k: v for k, v in env.items() if k not in CLAUDE_API_NAMES} if selected else env
    is_claude = (getattr(host, "agent_cfg", None) or {}).get("kind") == "claude"
    used = in_use_names(host, {**claude_live, **claude_saved} if is_claude else {**live, **env})
    base = []
    for vid, vname, rows in CATALOG:
        out = []
        for typ, name in rows:
            if typ == "oauth":
                saved, running = (claude_saved, claude_live) if name == "claude" else (env, live)
                st = _login_state(name, running)
                out.append({"type": "oauth", "name": name, "set": st == "in", "state": st, **_use(name, saved, running, srcs)})
            else:
                out.append(_row(typ, name, env, used, srcs, live, tid))
        base.append({"id": vid, "name": dict(vname), "rows": out})
    third = []
    names = set(n for n in env if env[n]) | {n for s in srcs for n in s["values"]}
    for name in sorted(names):
        if name == "BAILIAN_CODING_PLAN_API_KEY" or name in CATALOG_NAMES or name.upper().startswith(THIRD_SKIP) or not THIRD_RE.fullmatch(name):
            continue
        r = _row("key", name, env, used, srcs, live, tid)
        r.pop("type")
        third.append(r)
    # The deprecated row is visible only to repair an existing mistaken value; it cannot be filled/imported again.
    if env.get("BAILIAN_CODING_PLAN_API_KEY"):
        next(v for v in base if v["id"] == "bailian")["rows"].append(_row("sub", "BAILIAN_CODING_PLAN_API_KEY", env, used))
    from . import jev
    route = jev.resolve(st=host.st, prefs=getattr(host, "preferences", None), env={**live, **env})
    base[0]["name"] = {"zh": "Jev · 安全审核 · " + (route.mode or "待选择"), "en": "Jev · Safety review · " + (route.mode or "Choose a route")}
    from . import provider_setup
    return {"base": base, "third": third[:THIRD_MAX], "src": kf.public(srcs), "routing": provider_setup.routing(host)}


# ---------------------------------------------------------------- page tokens + one-time nonces (per device)
def import_note(host) -> str:
    """P495 #206: a bounded, names-only suggestion to the main Agent. No writer/approval bypass.

    Use P362's sources exactly (never discover arbitrary dotenv files); only known catalog
    names, not untrusted file labels or tails, enter model context. The phone re-lists and
    signs the current source/value fingerprint through the existing keys_op import flow.
    """
    now = time.monotonic()
    if now - getattr(host, "_key_import_checked", -1e9) < 60:
        return ""
    host._key_import_checked = now
    from . import keys_found as kf
    try:
        managed = env_path()
        current = read_env(managed)
        srcs = kf.sources(host, managed)
        names = {n for n in CATALOG_NAMES if not current.get(n) and
                 any(src["values"].get(n) for src in srcs if not src.get("why"))}
    except (OSError, ValueError, kf.Unsafe):
        return ""
    offered = getattr(host, "_key_import_offered", set())
    new = sorted(names - offered)
    if not new:
        return ""
    host._key_import_offered = offered | names
    found = ", ".join(new)
    if getattr(host, "lang", "zh") == "en":
        return ("\n[Agent J local key discovery] Existing registered sources contain: " + found +
                ". Proactively offer to import these keys. Ask the owner to open Settings → Models and API Key "
                "on the phone and confirm Import there. Only that existing signed entry may copy a value; "
                "never read or paste values into chat, and never add/search other .env files.\n")
    return ("\n〔Agent J 本机密钥发现〕已登记的本机来源已有同名 key：" + found +
            "。请主动向主人提议导入，指引主人在手机「设置 → 模型和 API Key」对应行确认「收进 Agent J 管理」。"
            "只走已有签名入口；不要读取或把秘密值写进聊天，不要自行导入，也不要添加或遍找其他 .env 文件。\n")


def _tokens(host) -> dict:
    if not hasattr(host, "_keys_tokens"):
        host._keys_tokens = {}
    return host._keys_tokens


def issue(host, device: str) -> tuple[str, str]:
    toks = _tokens(host).setdefault(device, OrderedDict())
    tid, n = secrets.token_hex(16), secrets.token_hex(16)
    toks[tid] = n
    while len(toks) > TOKENS_PER_DEVICE:
        toks.popitem(last=False)
    return tid, n


def rearm(host, device: str, tid: str) -> str | None:
    toks = _tokens(host).get(device)
    if toks is None or tid not in toks:
        return None
    toks[tid] = n = secrets.token_hex(16)
    return n


def listing(host, s, path: str | None = None) -> dict:
    """The `keys` message body (without t / r): {id, n, fa?, base, third}."""
    tid, n = issue(host, s.device)
    body = scan(host, path, tid)
    m = {"id": tid, "n": n, "button_ops": True}
    pk = host.st.passkey_of_device(s.device) if getattr(s, "device", None) else None
    if pk:
        m["fa"], m["fa_s"] = pk["id"], passkey.pk_state(pk)
    m.update(body)
    return m


# ---------------------------------------------------------------- checks and audit
def audit(host, op: str, name: str, result: str, device: str | None, **kw) -> None:
    rec = {"ts": int(time.time()), "kind": "keys", "op": op, "name": name, "result": result, "device": device,
           "channel": getattr(host, "channel", None)}
    rec.update({k: v for k, v in kw.items() if v is not None})
    host.st.append_private(elevate.log_path(host.st), json.dumps(rec, ensure_ascii=False))


def check(host, s, obj: dict) -> str | None:
    """→ None (a verified passkey assertion for this op / name / token / nonce) or why. The nonce is spent here."""
    op, name, tid = obj.get("op"), obj.get("name"), obj.get("id")
    toks = _tokens(host).get(s.device) or {}
    if not isinstance(tid, str) or tid not in toks:
        return "gone"
    n = toks[tid]
    toks[tid] = None                                    # one attempt per nonce
    if not n or obj.get("n") != n:
        return "passkey"
    if op in ("import", "move", "unify") and "sig" in obj:
        from . import controls
        target = {k: obj[k] for k in ("id", "op", "name", "n", "src", "keep", "fp") if k in obj}
        ts = obj.get("ts")
        try:
            if type(ts) is not int or abs(time.time() * 1000 - ts) > controls.TS_SKEW_MS:
                return "stale"
            sk = host.st.sign_key(s.device)
            return None if sk and controls.verify(sk, wire.unb64u(obj.get("sig", "")), host.channel, s.device,
                                                  "keys_op", n, ts, controls.object_digest("keys_op", target)) else "bad_signature"
        except (ValueError, TypeError, KeyError):
            return "bad_signature"
    pk = host.st.passkey_of_device(s.device)
    if not pk:
        return "no_passkey"
    if "fa" not in obj:
        return "passkey"
    try:
        f = passkey.approval_fields(obj["fa"])
        if f["id"] != pk["id"]:
            raise passkey.PasskeyError("bad", "credential")
        extra = import_extra(obj["src"], obj["keep"] is True, obj["fp"]) if op == "import" else None
        ch = passkey.elevate_challenge(host.channel, s.device, tid, kind(op), n, digest(op, name, extra))
        count = passkey.verify_assertion(pk, f, ch)
    except (passkey.PasskeyError, ValueError) as e:
        host.st.log("keys_passkey", device=s.device, reason=getattr(e, "detail", "bad"))
        return "passkey"
    host.st.passkey_count(s.device, pk["id"], count)
    return None


# ---------------------------------------------------------------- the phone
async def on_phone(host, s, t: str, obj: dict) -> None:
    r = obj.get("r")
    if not wire.is_rid(r):
        return
    if t == "keys_get":
        body = await asyncio.to_thread(listing, host, s)
        return await host.send_app(s, {"t": "keys", "r": r, **body})
    if t == "keys_op" and obj.get("op") == "check":
        from . import provider_setup
        if not host.st.sign_key(s.device):
            return await host.send_app(s, {"t": "keys_res", "r": r, "ok": False, "why": "no_key"})
        # No write, no secret returned. Only the selected vendor's fixed endpoints are contacted.
        if getattr(host, "_provider_row_check", False):
            return await host.send_app(s, {"t": "keys_res", "r": r, "ok": False, "why": "busy"})
        host._provider_row_check = True
        try:
            res = await asyncio.to_thread(provider_setup.check_key, host, obj.get("name"))
            await host.send_app(s, {"t": "keys_res", "r": r, **res})
        finally:
            host._provider_row_check = False
        return
    if t == "keys_op":
        return await _op(host, s, r, obj)
    if t == "keys_set":
        return await _set(host, s, r, obj)


async def _op(host, s, r, obj: dict) -> None:
    op, name = obj.get("op"), obj.get("name")
    shown = name if isinstance(name, str) and NAME_RE.fullmatch(name) else ""
    opv = op if op in OPS else ""

    async def reply(ok: bool, why: str | None = None, **extra) -> None:
        tid = obj.get("id")
        n = rearm(host, s.device, tid) if isinstance(tid, str) else None
        m = {"t": "keys_res", "r": r, "ok": ok, "op": opv, "name": shown, **extra}
        if why:
            m["why"] = why
        if n:
            m["n"] = n
        await host.send_app(s, m)

    from . import keys_found as kf
    bad_import = opv == "import" and not (isinstance(obj.get("src"), str) and kf.SRC_RE.fullmatch(obj["src"])
                                          and isinstance(obj.get("keep"), bool) and isinstance(obj.get("fp"), str)
                                          and _HEX16.fullmatch(obj["fp"]) and importable(shown))
    if not opv or not shown or bad_import or not isinstance(obj.get("id"), str) or not _HEX32.fullmatch(obj["id"]):
        host.st.log("keys_refused", device=s.device, reason="shape")
        return await reply(False, "shape")
    if not host.st.sign_key(s.device):                 # only an approved device (same as F17 / F32)
        host.st.log("keys_refused", device=s.device, reason="no_key")
        audit(host, opv, shown, "refused", s.device, reason="no_key")
        return await reply(False, "passkey")
    why = check(host, s, obj)
    if why:
        host.st.log("keys_refused", device=s.device, reason=why)
        audit(host, opv, shown, "refused", s.device, reason=why)
        return await reply(False, why)
    if opv in ("move", "unify"):
        from . import provider_setup
        try:
            if opv == "unify":
                res = await asyncio.to_thread(provider_setup.unify, host, shown.removeprefix("UNIFY_"))
            else:
                res = await asyncio.to_thread(provider_setup.move_key, host, shown)
        except (OSError, ValueError):
            res = {"ok": False, "why": "write"}
        audit(host, opv, shown, "ok" if res.get("ok") else "refused", s.device, confirmation="button")
        return await reply(bool(res.get("ok")), res.get("why"))
    if opv == "import":
        res, why, extra = await asyncio.to_thread(do_import, host, shown, obj["src"], obj["keep"], obj["id"], obj["fp"])
        audit(host, opv, shown, res, s.device, confirmation="button", **extra)
        host.st.log("keys_import", device=s.device, result=res)
        if why:
            return await reply(False, why)
        return await reply(True, old=extra.get("old"))
    if opv == "copy":
        env = await asyncio.to_thread(read_env)
        v = env.get(shown) or ""
        env = None  # noqa: F841 — drop the other values
        if not v:
            audit(host, opv, shown, "missing", s.device, passkey="uv")
            return await reply(False, "missing")
        try:
            await reply(True, value=v)
        finally:
            v = None  # noqa: F841 — str cannot be wiped; drop the reference
        audit(host, opv, shown, "copied", s.device, passkey="uv")
        host.st.log("keys_copy", device=s.device)
        return
    try:
        done = await asyncio.to_thread(delete_name, shown)
    except (elevate.Refused, OSError) as e:
        host.st.log("keys_refused", device=s.device, reason="write", detail=type(e).__name__)
        audit(host, opv, shown, "failed", s.device, passkey="uv")
        return await reply(False, "missing")
    audit(host, opv, shown, "deleted" if done else "missing", s.device, passkey="uv")
    host.st.log("keys_delete", device=s.device, result="deleted" if done else "missing")
    return await reply(True) if done else await reply(False, "missing")


def do_import(host, name: str, sid: str, keep: bool, tid: str = "", fp: str = "") -> tuple[str, str | None, dict]:
    """P362 「收进 Agent J 管理」: copy NAME's value from source `sid` into the key file (the ordinary env writer: one line
    replaced or appended, 0600, temp + rename), then — only when not `keep` — comment out NAME's lines in that source file.
    → (audit result, why refused or None, audit extras: src label, old = kept | commented | comment_failed)."""
    from . import keys_found as kf
    if not importable(name):
        return "refused", "shape", {}
    managed = env_path()
    if read_env(managed).get(name):
        return "refused", "exists", {}
    src = next((x for x in kf.sources(host, managed) if x["id"] == sid), None)
    if src is None or src.get("why"):
        return "refused", "gone", {}
    info = {"src": src["label"]}
    v = src["values"].get(name)
    if not v:
        return "missing", "missing", info
    if not kf.same(kf.fingerprint(tid, name, sid, v), fp):
        return "refused", "changed", info              # the value changed after the owner looked: re-list, nothing copied
    if not keep and src["kind"] == "systemd":
        return "refused", "shape", info
    p = pathlib.Path(managed)
    if not p.parent.exists():
        with contextlib.suppress(OSError):
            p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    b = bytearray(v.encode("utf-8"))
    v = None  # noqa: F841 — str cannot be wiped; drop the reference
    try:
        spec = elevate.parse_dest("env:" + str(p) + "#" + name, name, None, host.st.root)
        elevate.write_secret(spec, b)
    except (elevate.Refused, OSError):
        return "failed", "write", info
    finally:
        elevate.wipe(b)
    if keep:
        return "imported", None, {**info, "old": "kept"}
    try:
        done = kf.comment_out(src["path"], name)
    except (kf.Unsafe, OSError, UnicodeError):
        done = False
    return "imported", None, {**info, "old": "commented" if done else "comment_failed"}


def _purpose(host, name: str) -> str:
    zh = getattr(host, "lang", "en") == "zh"
    for _, vname, rows in CATALOG:
        if any(n == name for _, n in rows):
            return vname["zh" if zh else "en"] + " API Key"
    return name + " API Key"


async def _set(host, s, r, obj: dict) -> None:
    name, scope = obj.get("name"), obj.get("scope")
    if not isinstance(name, str) or not NAME_RE.fullmatch(name) or scope not in (None, "tts"):
        return await host.send_app(s, {"t": "keys_res", "r": r, "ok": False, "op": "set", "name": "", "why": "shape"})
    if scope == "tts":
        from . import shared_tts
        if name not in shared_tts.CREDENTIAL_NAMES or not host._paired_live(s):
            return await host.send_app(s, {"t": "keys_res", "r": r, "ok": False, "op": "set", "name": "", "why": "shape"})
    if not host.st.sign_key(s.device):
        audit(host, "set", name, "refused", s.device, reason="no_key")
        return await host.send_app(s, {"t": "keys_res", "r": r, "ok": False, "op": "set", "name": name, "why": "passkey"})
    if not hasattr(host, "_keys_cards"):
        host._keys_cards = set()
    pending = (scope, name) if scope else name
    if pending in host._keys_cards:                    # one open card per destination and name
        return await host.send_app(s, {"t": "keys_res", "r": r, "ok": False, "op": "set", "name": name, "why": "busy"})
    host._keys_cards.add(pending)
    try:
        card = await asyncio.to_thread(build_card, host, name, scope=scope) if scope else await asyncio.to_thread(build_card, host, name)
    except asyncio.CancelledError:
        host._keys_cards.discard(pending)
        raise
    except (elevate.Refused, OSError) as e:
        host._keys_cards.discard(pending)
        reason = getattr(e, "why", "io")
        host.st.log("keys_refused", device=s.device, reason=reason)
        audit(host, "set", name, "refused", s.device, reason=reason)
        return await host.send_app(s, {"t": "keys_res", "r": r, "ok": False, "op": "set", "name": name, "why": "shape"})
    # The receive-task owner context intentionally does not propagate to background tasks.
    # Re-establish it only for this admitted, still-live paired remote; never for Agent requests.
    async def run():
        from . import provenance
        replied = False
        async def opened(c):
            nonlocal replied
            if not host._paired_live(s):
                return
            audit(host, "set", name, "card", s.device)
            msg = host.elevate.card_msg(c, s)
            replied = await host.send_app(s, {"t": "keys_res", "r": r, "ok": True,
                                             "op": "set", "name": name, "card": msg})
        try:
            with provenance.paired_request(lambda: host._paired_live(s)):
                card["only"] = s.device
                card["settings_origin"] = "keys"      # 0.30.6 / 0.30.7: Settings → keys page (elevate.settings_origin)
                result = await host.elevate.request(card, on_card=opened)
            if not replied:
                await host.send_app(s, {"t": "keys_res", "r": r, "ok": False, "op": "set",
                                        "name": name, "why": result.get("result", "failed")})
        except (OSError, ValueError):
            if not replied:
                await host.send_app(s, {"t": "keys_res", "r": r, "ok": False, "op": "set", "name": name, "why": "failed"})
        finally:
            host._keys_cards.discard(pending)
    host._bg(run(), "keys_set")


def build_card(host, name: str, *, scope=None) -> dict:
    """Build the existing signed secret card for a Host-selected destination."""
    if scope == "tts":
        from . import shared_tts
        if name not in shared_tts.CREDENTIAL_NAMES:
            raise elevate.Refused("shape", "unknown read-aloud key name")
        p = shared_tts.credential_file()
    else:
        p = pathlib.Path(env_path())
    if not p.parent.exists():
        with contextlib.suppress(OSError):
            p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    card = elevate.norm_secret({"name": name, "purpose": _purpose(host, name), "dest": "env:" + str(p) + "#" + name},
                               host.st.root)
    card["button_only"] = False  # UV list: inserting/replacing secrets always requires fresh UV.
    if scope == "tts":
        card["key_scope"] = "tts"
    return card
