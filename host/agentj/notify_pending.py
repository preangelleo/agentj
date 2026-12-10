"""R-0087: ARCHITECTURE「CURRENT / R-0087」."""
from __future__ import annotations

import asyncio
import contextlib
import contextvars
import hashlib
import json
import os
import re
import secrets
import sys
import time

from . import notify

TOOL = "agentj notify allow"
DIR = "notify-pending"
PER_NAME, TOTAL, TTL, DENY_COOL, CARDS = 5, 50, 24 * 3600, 24 * 3600, 3
CRON = frozenset(("cron", "crond", "anacron", "atd", "fcron"))
_KEYS = {"name", "origin", "at", "title", "text", "files", "state"}
_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@:-]{0,127}")


def origin_from(cgroup=None, comms=(), env=None, mac=False):
    if any(c in CRON for c in comms):
        return "cron"
    if mac:
        if env is None:
            return None
        lb = env.get("XPC_SERVICE_NAME") or ""
        return "launchd:" + lb if _LABEL.fullmatch(lb) and lb != "0" and not lb.startswith("application.") else "session"
    if cgroup is None:
        return None
    parts = next((ln[3:] for ln in cgroup.splitlines() if ln.startswith("0::")), "").split("/")
    leaf = next((p for p in reversed(parts) if p.endswith((".service", ".scope"))), "")
    if leaf.endswith(".service") and not leaf.startswith("user@") and _LABEL.fullmatch(leaf):
        return ("systemd-user:" if any(p.startswith("user@") for p in parts) else "systemd:") + leaf
    return "session"


def _cgroup(pid):
    try:
        with open(f"/proc/{pid}/cgroup") as f:
            return f.read(8192)
    except OSError:
        return None


def _comms(pid):
    from .ctl_auth import ancestors
    out = []
    for p in ancestors(pid)[:16]:
        with contextlib.suppress(OSError), open(f"/proc/{p}/comm") as f:
            out.append(f.read(64).strip())
    return tuple(out)


def _mac_env(pid):
    try:
        from .term_mac import LIB
        got = LIB.args(pid)
    except Exception:  # noqa: BLE001
        return None
    return dict(e.split("=", 1) for e in got[1] if "=" in e) if got else None


def origin_of(pid):
    if type(pid) is not int or pid <= 1:
        return None
    if sys.platform == "darwin":
        return origin_from(env=_mac_env(pid), comms=_comms(pid), mac=True)
    return origin_from(cgroup=_cgroup(pid), comms=_comms(pid))


def staging(prefs) -> bool:
    from . import preference_values as preferences
    return preferences.get(prefs or {}, "notify.staging", True) is not False


def _path(st):
    return st.root / DIR / "pending.json"


def load(st) -> dict:
    now = time.time()
    try:
        doc = json.loads(_path(st).read_bytes())
        items, denied = dict(doc["items"]), dict(doc["denied"])
    except (OSError, ValueError, KeyError, TypeError):
        items, denied = {}, {}
    return {"items": {k: v for k, v in items.items() if isinstance(v, dict) and _KEYS <= set(v) and now - v["at"] < TTL},
            "denied": {k: v for k, v in denied.items() if isinstance(v, list) and len(v) == 2 and v[0] > now}}


def mutate(st, fn):
    (st.root / DIR).mkdir(mode=0o700, exist_ok=True)
    with st.file_lock("notify-pending"):
        doc = load(st)
        out = fn(doc)
        st.write_private(_path(st), json.dumps(doc, ensure_ascii=False).encode())
    return out


def _h(name):
    return hashlib.sha256(name.encode()).hexdigest()[:8]


def _file(st, path):
    name = os.path.basename(path)[:notify.media.NAME_MAX] or "file"
    if not os.path.isabs(path) or "\0" in path:
        raise notify.Refused("shape")
    notify._place_ok(st, os.path.realpath(path), path, name)
    if os.path.splitext(path)[1].lower() not in notify.EXTS:
        raise notify.Refused("type", name)
    ident = notify.attachment_identity(path)
    if ident is None or os.lstat(path).st_uid != os.getuid():
        raise notify.Refused("gone", name)
    if not 0 < ident[5] <= notify.FILE_MAX:
        raise notify.Refused("too_big" if ident[5] else "empty", name)
    return list(ident)


def _hold(st, name, origin, title, text, files):
    files = [_file(st, f) for f in files]

    def put(doc):
        cool = doc["denied"].get(name)
        if cool:
            cool[1] += 1
            return "denied"
        n = sum(v["name"] == name for v in doc["items"].values())
        if n >= PER_NAME or len(doc["items"]) >= TOTAL:
            return "full"
        doc["items"][secrets.token_hex(8)] = {"name": name, "origin": origin, "at": time.time(), "title": title,
                                              "text": text, "files": files, "state": "wait"}
        return n + 1
    return mutate(st, put)


async def hold(host, name, title, text, files, pid) -> dict:
    origin = await asyncio.to_thread(origin_of, pid)
    if origin is None:
        raise notify.Refused("unknown")
    got = await asyncio.to_thread(_hold, host.st, name, origin, title, text, files)
    if isinstance(got, str):
        host.st.log("notify_held_drop", name_hash=_h(name), reason=got)
        raise notify.Refused(got)
    host.st.log("notify_held", name_hash=_h(name), count=got, files=len(files))
    offer(host, name)
    return {"ok": True, "held": True, "delivered": 0, "count": got}


def _cards(host) -> dict:
    return host.__dict__.setdefault("_notify_cards", {})


def offer(host, name, issued=None) -> str:
    cards, q = _cards(host), host.__dict__.setdefault("_notify_queue", [])
    if name in cards and not cards[name].done():
        return "pending"
    if sum(not t.done() for t in cards.values()) >= CARDS:
        if issued:
            return "cards"
        q += [name][:name not in q]
        return "queued"
    cards[name] = asyncio.get_running_loop().create_task(_card(host, name, issued), context=None if issued else contextvars.Context())
    return "sent"


def _summary(en, name, origin, n):
    if en:
        return (f"Automation “{name}” wants to post here\nOrigin (host-observed, unverified): {origin}\n" +
                (f"{n} held, hidden until allowed\nAllow: register, send these {n}\nDeny: delete, quiet 24 h" if n else
                 "Allow: register it"))
    return (f"自动化「{name}」想往手机发消息\n来源（主机观察，未核实）：{origin}\n" +
            (f"已暂存 {n} 条，允许前不显示\n允许：登记并补发这 {n} 条\n拒绝：删除，24 小时内不再弹卡" if n else "允许：登记它"))


async def _card(host, name, issued):
    from . import card_turn, provenance
    try:
        doc = await asyncio.to_thread(load, host.st)
        wait = sorted((v["at"], k, v["origin"]) for k, v in doc["items"].items() if v["name"] == name and v["state"] == "wait")
        if issued or wait and notify.switch(host.preferences, name) is not False and staging(host.preferences) and not host.stopped():
            origin = wait[0][2] if wait else "owner-request"
            ids = [k for _, k, o in wait if o == origin]
            en = str(getattr(host, "lang", "") or "").startswith("en")
            inp = {"summary": _summary(en, name, origin, len(ids)), "name": name, "origin": origin, "held": ids,
                   "nonce": secrets.token_hex(8)}
            with contextlib.nullcontext() if issued else provenance.request_source({"kind": "unknown"}):
                ans = await host.ask(TOOL, inp, batch=False, grant_info=True, always_ask=True, ttl=TTL,
                                     _front={"title": f"登记自动化「{name}」？", "title_en": f"Register automation “{name}”?"},
                                     _issued=issued or card_turn.capture(host, hosted=True))
            if await decide(host, inp, ans) == "allow" and any(v["name"] == name and v["state"] == "wait" for v in (await asyncio.to_thread(load, host.st))["items"].values()):
                host._notify_queue[:0] = [name]
    except Exception as e:  # noqa: BLE001
        host.st.log("notify_held_card_failed", reason=type(e).__name__)
    if _cards(host).get(name) is asyncio.current_task():
        del _cards(host)[name]
    q = host.__dict__.get("_notify_queue") or []
    while q and sum(not t.done() for t in _cards(host).values()) < CARDS:
        offer(host, q.pop(0))


def _proof(st, inp, ans):
    from . import approvals
    g = ans.get("grant_info") or {}
    rid, dev, pub = g.get("rid"), g.get("device"), g.get("sign_pub")
    if ans.get("behavior") != "allow" or not (rid and dev and pub) or st.sign_key(dev) != pub:
        return None
    rows = [r for r in approvals.read_log(st) if r.get("id") == rid]
    return rid if (len(rows) == 1 and rows[0].get("tool") == TOOL and rows[0].get("decision") == "allow"
                   and rows[0].get("reason") == "device" and rows[0].get("device") == dev
                   and rows[0].get("input_sha256") == approvals.input_digest(inp)
                   and approvals.check_record(st, rows[0]) == "ok") else None


async def decide(host, inp, ans) -> str:
    st, name, held = host.st, inp.get("name"), inp.get("held")
    if not isinstance(name, str) or not isinstance(held, list):
        return "shape"
    if ans.get("behavior") == "deny" and ans.get("reason") == "device":
        def deny(doc):
            gone = [k for k, v in doc["items"].items() if v["name"] == name and v["state"] == "wait"]
            for k in gone:
                del doc["items"][k]
            doc["denied"][name] = [time.time() + DENY_COOL, 0]
            return len(gone)
        st.log("notify_held_decision", name_hash=_h(name), result="deny", count=await asyncio.to_thread(mutate, st, deny))
        return "deny"
    rid = await asyncio.to_thread(_proof, st, inp, ans)
    if rid is None:
        st.log("notify_held_decision", name_hash=_h(name), result=str(ans.get("reason") or "not_approved")[:24])
        return "none"

    if notify.switch(host.preferences, name) is not True:
        await _register(host, name)               # before any "ok" (sec r1 M-2)

    def approve(doc):
        n = 0
        for k, v in doc["items"].items():
            if k in held and v["name"] == name and v["state"] == "wait" and v["origin"] == inp.get("origin"):
                v["state"], v["rid"], n = "ok", rid, n + 1
        doc["denied"].pop(name, None)
        return n
    st.log("notify_held_decision", name_hash=_h(name), result="allow", count=await asyncio.to_thread(mutate, st, approve),
           request=rid)
    await replay(host)
    return "allow"


async def _register(host, name):
    res = await host.set_pref("notify.automations", update=lambda prefs: notify.with_switch(prefs, name, True))
    host.st.log("notify_switch", status="on" if res.get("ok") else "failed", by="card")


def _staged(st, item):
    recs, missing = [], []
    for f in item["files"]:
        try:
            r = notify.stage(st, f[0])
        except notify.Refused:
            r = None
        if r is not None and list(r.get("_source_identity") or ()) == f:
            recs.append(r)
        else:
            notify.drop([r] if r else [])
            missing.append(f[0])
    return recs, missing


def _claim(doc, k, sw):
    v = doc["items"].get(k)
    if v is None or v["state"] != "ok":
        return False
    if sw is not True:
        del doc["items"][k]
        return False
    v["state"] = "sending"
    return True


async def replay(host) -> int:
    st, sent = host.st, 0
    for k, v in sorted((await asyncio.to_thread(load, st))["items"].items(), key=lambda kv: kv[1]["at"]):
        if host.stopped() or not notify.enabled(host.preferences):
            break
        if v["state"] != "ok":
            continue
        sw = notify.switch(host.preferences, v["name"])
        if not await asyncio.to_thread(mutate, st, lambda d, k=k, sw=sw: _claim(d, k, sw)):
            continue
        recs, missing = await asyncio.to_thread(_staged, st, v)
        text = v["text"] + ("\n\n（附件等待期间变了或不见了，未补发 / changed or missing, not sent）：" +
                            "、".join(map(os.path.basename, missing)) if missing else "")
        notify.deliver(host, v["name"], v["title"], text, recs, [f[0] for f in v["files"] if f[0] not in missing])
        await asyncio.to_thread(mutate, st, lambda d, k=k: d["items"].pop(k, None))
        sent += 1
    return sent


async def resume(host, delay=0.0) -> None:
    await asyncio.sleep(delay)
    if not (host.st.root / DIR).is_dir():
        return
    try:
        def cut(doc):
            gone = [k for k, v in doc["items"].items() if v["state"] == "sending"]
            for k in gone:
                del doc["items"][k]
            return len(gone), {v["name"] for v in doc["items"].values() if v["state"] == "wait"}
        n, waiting = await asyncio.to_thread(mutate, host.st, cut)
        if n:
            host.st.log("notify_held_decision", result="uncertain", count=n)
        await replay(host)
        for name in sorted(waiting) if staging(host.preferences) and not host.stopped() else ():
            if notify.switch(host.preferences, name) is None:
                offer(host, name)
    except (OSError, ValueError, KeyError, TypeError) as e:
        host.st.log("notify_held_resume_failed", reason=type(e).__name__)


async def request(host, req, peer) -> dict:
    from . import automation_grant, card_turn
    name = req.get("name")
    try:
        notify.check_name(name)
    except notify.Refused:
        return {"ok": False, "why": "shape"}
    if not automation_grant.owner_turn(host, peer, await asyncio.to_thread(automation_grant.owner_facts, host, peer)):
        host.st.log("notify_request", name_hash=_h(name), result="owner_turn")
        return {"ok": False, "why": "owner_turn"}
    if await asyncio.to_thread(automation_grant.context_refusal, host):
        return {"ok": False, "why": "context"}
    if notify.switch(host.preferences, name) is True:
        return {"ok": True, "registered": True}
    got = offer(host, name, card_turn.capture(host))
    host.st.log("notify_request", name_hash=_h(name), result=got)
    return {"ok": False, "why": got} if got == "cards" else {"ok": True, "card": got}
